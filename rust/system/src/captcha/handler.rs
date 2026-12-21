use axum::Router;
use axum::extract::State;
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::security::Access;
use yudao_framework::web::ValidatedJson;
use yudao_framework::{Error, Result};

use yudao_framework::captcha::{CaptchaMode, CaptchaType, RepError, check, generate};

use crate::Ctx;

/// Java `CaptchaController`：`@PermitAll @TenantIgnore`，返回 AJ 原生 `ResponseModel`，不包 `CommonResult`。
pub(crate) fn admin_router() -> Router<Ctx> {
    Access::PERMIT_ALL_TENANT_IGNORE.apply(
        Router::new()
            .route("/system/captcha/get", post(get_captcha))
            .route("/system/captcha/check", post(check_captcha)),
    )
}

/// AJ `CaptchaVO` 中客户端会传的字段，未知字段忽略。
#[derive(Debug, Default, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct CaptchaReqVo {
    captcha_type: Option<String>,
    point_json: Option<String>,
    token: Option<String>,
    client_uid: Option<String>,
    ts: Option<i64>,
}

impl Validate for CaptchaReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        Ok(())
    }
}

/// AJ `CaptchaVO` 的输出，字段顺序与 Java 声明一致，空值输出 `null`。
#[derive(Debug, Default, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct CaptchaVo {
    captcha_id: Option<String>,
    project_code: Option<String>,
    captcha_type: Option<String>,
    captcha_original_path: Option<String>,
    captcha_font_type: Option<String>,
    captcha_font_size: Option<i32>,
    secret_key: Option<String>,
    original_image_base64: Option<String>,
    point: Option<String>,
    jigsaw_image_base64: Option<String>,
    word_list: Option<Vec<String>>,
    point_list: Option<Vec<String>>,
    point_json: Option<String>,
    token: Option<String>,
    result: bool,
    captcha_verification: Option<String>,
    client_uid: Option<String>,
    ts: Option<i64>,
    browser_info: Option<String>,
}

/// AJ `ResponseModel`：`{repCode, repMsg, repData, success}`，HTTP 200。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct ResponseModel {
    rep_code: &'static str,
    rep_msg: Option<String>,
    rep_data: Option<CaptchaVo>,
    success: bool,
}

impl ResponseModel {
    fn success_data(data: CaptchaVo) -> Self {
        Self {
            rep_code: "0000",
            rep_msg: None,
            rep_data: Some(data),
            success: true,
        }
    }

    fn error(error: RepError) -> Self {
        Self {
            rep_code: error.code,
            rep_msg: Some(error.msg),
            rep_data: None,
            success: false,
        }
    }
}

impl IntoResponse for ResponseModel {
    fn into_response(self) -> Response {
        axum::Json(self).into_response()
    }
}

/// 基线 `aj.captcha.type: blockPuzzle` 只有一种实现，忽略请求的类型；`default` 按请求分发。
fn resolve_type(
    mode: CaptchaMode,
    requested: Option<&str>,
) -> Result<std::result::Result<CaptchaType, RepError>> {
    match mode {
        CaptchaMode::Single(kind) => Ok(Ok(kind)),
        CaptchaMode::Default => match requested.filter(|value| !value.is_empty()) {
            None => Ok(Err(RepError::blank("类型"))),
            // Java：未知类型取到 null 实例后 NPE，落入 500 系统异常
            Some(value) => CaptchaType::parse(value)
                .map(Ok)
                .ok_or_else(|| Error::internal(format!("未知的验证码类型 {value}"))),
        },
    }
}

/// 获得验证码。Java：`CaptchaController#get`。
#[utoipa::path(
    post,
    path = "/admin-api/system/captcha/get",
    tag = "管理后台 - 验证码",
    summary = "获得验证码",
    request_body = CaptchaReqVo,
    responses((status = 200, description = "ResponseModel")),
    security(())
)]
async fn get_captcha(
    State(ctx): State<Ctx>,
    ValidatedJson(request): ValidatedJson<CaptchaReqVo>,
) -> Result<ResponseModel> {
    let kind = match resolve_type(ctx.captcha.mode, request.captcha_type.as_deref())? {
        Ok(kind) => kind,
        Err(error) => return Ok(ResponseModel::error(error)),
    };
    Ok(match generate(&ctx.redis, &ctx.captcha, kind).await? {
        Ok(generated) => ResponseModel::success_data(CaptchaVo {
            secret_key: Some(generated.secret_key),
            original_image_base64: Some(generated.original_image_base64),
            jigsaw_image_base64: generated.jigsaw_image_base64,
            word_list: generated.word_list,
            token: Some(generated.token),
            ..CaptchaVo::default()
        }),
        Err(error) => ResponseModel::error(error),
    })
}

/// 校验验证码。成功时回显请求并置 `result=true`。Java：`CaptchaController#check`。
#[utoipa::path(
    post,
    path = "/admin-api/system/captcha/check",
    tag = "管理后台 - 验证码",
    summary = "校验验证码",
    request_body = CaptchaReqVo,
    responses((status = 200, description = "ResponseModel")),
    security(())
)]
async fn check_captcha(
    State(ctx): State<Ctx>,
    ValidatedJson(request): ValidatedJson<CaptchaReqVo>,
) -> Result<ResponseModel> {
    let kind = match resolve_type(ctx.captcha.mode, request.captcha_type.as_deref())? {
        Ok(kind) => kind,
        Err(error) => return Ok(ResponseModel::error(error)),
    };
    let token = match (ctx.captcha.mode, request.token.as_deref()) {
        (CaptchaMode::Default, None | Some("")) => {
            return Ok(ResponseModel::error(RepError::blank("token")));
        }
        // 单一类型模式没有前置校验：token 为 null 时查 `RUNNING:CAPTCHA:null`
        (_, token) => token.unwrap_or("null").to_owned(),
    };
    let _ = &request.client_uid; // 频率限制未开启时不使用
    Ok(
        match check(&ctx.redis, kind, &token, request.point_json.as_deref()).await? {
            Ok(()) => ResponseModel::success_data(CaptchaVo {
                captcha_type: request.captcha_type,
                point_json: request.point_json,
                token: request.token,
                ts: request.ts,
                result: true,
                ..CaptchaVo::default()
            }),
            Err(error) => ResponseModel::error(error),
        },
    )
}
