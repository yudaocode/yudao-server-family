use axum::Router;
use axum::extract::{RawQuery, State};
use axum::routing::{delete, get, post, put};
use yudao_framework::apilog::without_access_log;
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{
    MessagePageQuery, NotifyMessageRespVo, NotifyTemplateRespVo, NotifyTemplateSaveReqVo,
    NotifyTemplateSendReqVo, NotifyTemplateSimpleRespVo, TemplatePageQuery,
};
use super::service;
use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    let template = Router::new()
        .route(
            "/system/notify-template/create",
            post(permission(create_template, "system:notify-template:create")),
        )
        .route(
            "/system/notify-template/update",
            put(permission(update_template, "system:notify-template:update")),
        )
        .route("/system/notify-template/delete", delete(delete_template))
        .route(
            "/system/notify-template/delete-list",
            delete(delete_template_list),
        )
        .route("/system/notify-template/get", get(get_template))
        .route("/system/notify-template/page", get(get_template_page))
        .route(
            "/system/notify-template/list-all-simple",
            get(get_simple_templates),
        )
        .route(
            "/system/notify-template/simple-list",
            get(get_simple_templates),
        )
        .route(
            "/system/notify-template/send-notify",
            post(permission(
                send_notify,
                "system:notify-template:send-notify",
            )),
        );
    let message = Router::new()
        .route("/system/notify-message/get", get(get_message))
        .route("/system/notify-message/page", get(get_message_page))
        .route("/system/notify-message/my-page", get(get_my_message_page))
        .route("/system/notify-message/update-read", put(update_read))
        .route(
            "/system/notify-message/update-all-read",
            put(update_all_read),
        )
        .route(
            "/system/notify-message/get-unread-list",
            get(get_unread_list),
        )
        .route(
            "/system/notify-message/get-unread-count",
            // 前端轮询该接口，Java 标注 @ApiAccessLog(enable = false)
            without_access_log(get(get_unread_count)),
        );
    Access::AUTHENTICATED.apply(template.merge(message))
}

// ========== 模板 ==========

#[utoipa::path(post, path = "/admin-api/system/notify-template/create", tag = "管理后台 - 站内信模版", summary = "创建站内信模版", request_body = NotifyTemplateSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/notify-template/update", tag = "管理后台 - 站内信模版", summary = "更新站内信模版", request_body = NotifyTemplateSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notify-template/delete", tag = "管理后台 - 站内信模版", summary = "删除站内信模版", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-template:delete").await?;
    service::delete_template(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notify-template/delete-list", tag = "管理后台 - 站内信模版", summary = "批量删除站内信模版", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:notify-template:delete").await?;
    service::delete_template_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/notify-template/get", tag = "管理后台 - 站内信模版", summary = "获得站内信模版", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<NotifyTemplateRespVo>)))]
async fn get_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<NotifyTemplateRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-template:query").await?;
    let template = service::get_template(&ctx.db, id).await?;
    Ok(CommonResult::success(template.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-template/page",
    tag = "管理后台 - 站内信模版",
    summary = "获得站内信模版分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<NotifyTemplateRespVo>>))
)]
async fn get_template_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyTemplateRespVo>>> {
    let page = params.page_param()?;
    let query = TemplatePageQuery {
        code: params.prop_string("code"),
        name: params.prop_string("name"),
        status: params.prop_i32("status")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:notify-template:query").await?;
    let result = service::get_template_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-template/simple-list",
    tag = "管理后台 - 站内信模版",
    summary = "获得站内信模版精简列表（只包含开启的）",
    responses((status = 200, body = CommonResult<Vec<NotifyTemplateSimpleRespVo>>))
)]
async fn get_simple_templates(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<NotifyTemplateSimpleRespVo>>> {
    let list = service::get_enabled_templates(&ctx.db).await?;
    let list = list
        .into_iter()
        .map(|t| NotifyTemplateSimpleRespVo {
            id: JsonLong(t.id),
            name: t.name,
            code: t.code,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

/// `userType` 为会员（1）时发给会员，其余都按管理员发送（与 Java 一致）。
#[utoipa::path(post, path = "/admin-api/system/notify-template/send-notify", tag = "管理后台 - 站内信模版", summary = "发送站内信", request_body = NotifyTemplateSendReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn send_notify(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSendReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let target = if req.user_type == Some(user_type::MEMBER.into()) {
        user_type::MEMBER
    } else {
        user_type::ADMIN
    };
    let id = service::send_single_notify(
        &ctx.db,
        &caller.tenant,
        req.user_id.unwrap_or_default(),
        target,
        req.template_code.as_deref().unwrap_or_default(),
        req.template_params.0,
    )
    .await?;
    Ok(CommonResult::success(id.map(JsonLong)))
}

// ========== 消息 ==========

#[utoipa::path(get, path = "/admin-api/system/notify-message/get", tag = "管理后台 - 我的站内信", summary = "获得站内信", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<NotifyMessageRespVo>)))]
async fn get_message(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<NotifyMessageRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-message:query").await?;
    let message = service::get_message(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(message.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/page",
    tag = "管理后台 - 我的站内信",
    summary = "获得站内信分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("templateCode" = Option<String>, Query),
        ("templateType" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<NotifyMessageRespVo>>))
)]
async fn get_message_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyMessageRespVo>>> {
    let page = params.page_param()?;
    let query = MessagePageQuery {
        user_id: params.prop_i64("userId")?,
        user_type: params.prop_i32("userType")?,
        template_code: params.prop_string("templateCode"),
        template_type: params.prop_i32("templateType")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:notify-message:query").await?;
    let result = service::get_message_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/my-page",
    tag = "管理后台 - 我的站内信",
    summary = "获得我的站内信分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query),
        ("readStatus" = Option<bool>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<NotifyMessageRespVo>>))
)]
async fn get_my_message_page(
    State(ctx): State<Ctx>,
    caller: Caller,
    RawQuery(query): RawQuery,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyMessageRespVo>>> {
    let page = params.page_param()?;
    let read_status = bind_boolean_field(query.as_deref(), "readStatus")?;
    let result = service::get_my_message_page(
        &ctx.db,
        &caller.tenant,
        caller.user.id,
        page,
        read_status,
        params.prop_datetime_range("createTime")?,
    )
    .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// Spring `WebDataBinder` 把查询参数绑定到 `Boolean` 字段（`NotifyMessageMyPageReqVO#readStatus`）：
/// - 只认字段名本身，`readStatus[]` 不算；字段没有时 `!readStatus` 给默认值；
/// - 字段与默认值都没有时，`_readStatus` 是字段标记（不看值），Boolean 取 `false`；
/// - 有多个值时取第一个转换，失败时按 `String[]` 报整串（逗号连接）；单个值失败按 `String` 报原值（不去空白）；
/// - 转换同 `StringToBooleanConverter`：去空白、忽略大小写，空串为 null。
fn bind_boolean_field(query: Option<&str>, name: &str) -> Result<Option<bool>> {
    let pairs: Vec<(String, String)> = form_urlencoded::parse(query.unwrap_or_default().as_bytes())
        .map(|(key, value)| (key.into_owned(), value.into_owned()))
        .collect();
    let values_of = |key: &str| -> Vec<&str> {
        pairs
            .iter()
            .filter(|(candidate, _)| candidate == key)
            .map(|(_, value)| value.as_str())
            .collect()
    };
    let mut values = values_of(name);
    if values.is_empty() {
        values = values_of(&format!("!{name}"));
    }
    let Some(first) = values.first() else {
        return Ok(values_of(&format!("_{name}")).first().map(|_| false));
    };
    match first.trim().to_ascii_lowercase().as_str() {
        "" => Ok(None),
        "true" | "on" | "yes" | "1" => Ok(Some(true)),
        "false" | "off" | "no" | "0" => Ok(Some(false)),
        _ => {
            let (kind, text) = if values.len() == 1 {
                ("java.lang.String", (*first).to_owned())
            } else {
                ("java.lang.String[]", values.join(","))
            };
            Err(Error::invalid_param(&format!(
                "Failed to convert property value of type '{kind}' to required type 'java.lang.Boolean' for property '{name}'; Invalid boolean value [{text}]"
            )))
        }
    }
}

#[utoipa::path(put, path = "/admin-api/system/notify-message/update-read", tag = "管理后台 - 我的站内信", summary = "标记站内信为已读", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn update_read(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    // Java `in(id, ids)`：空集合拼出 `IN ()` 报系统异常
    let ids = params
        .required_long_list("ids")
        .map_err(|error| list_conversion_error(&params, "ids", error))?;
    let ids = yudao_framework::db::select_ids(&ids)?;
    service::update_read(&ctx.db, &caller.tenant, caller.user.id, Some(&ids)).await?;
    Ok(CommonResult::success(Some(true)))
}

/// `@RequestParam List<Long>` 单个值转换失败时，Spring 的 `MethodArgumentTypeMismatchException` 报整个原值转
/// `java.util.List` 失败（`Method parameter 'ids': Failed to convert value of type 'java.lang.String' to required type
/// 'java.util.List'; For input string: "1,x"`），而不是失败的那一段转 `Long`。
fn list_conversion_error(params: &RequestParams, name: &str, error: Error) -> Error {
    if let (Error::Service { msg, .. }, [raw]) = (&error, params.all(name).as_slice())
        && msg.starts_with("请求参数类型错误:Failed to convert value")
    {
        return Error::bad_request(format!(
            "请求参数类型错误:Method parameter '{name}': Failed to convert value of type 'java.lang.String' to required type 'java.util.List'; For input string: \"{raw}\""
        ));
    }
    error
}

#[utoipa::path(
    put,
    path = "/admin-api/system/notify-message/update-all-read",
    tag = "管理后台 - 我的站内信",
    summary = "标记所有站内信为已读",
    responses((status = 200, body = CommonResult<bool>))
)]
async fn update_all_read(State(ctx): State<Ctx>, caller: Caller) -> Result<CommonResult<bool>> {
    service::update_read(&ctx.db, &caller.tenant, caller.user.id, None).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/notify-message/get-unread-list", tag = "管理后台 - 我的站内信", summary = "获取当前用户的最新站内信列表，默认 10 条", params(("size" = Option<i32>, Query)), responses((status = 200, body = CommonResult<Vec<NotifyMessageRespVo>>)))]
async fn get_unread_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<NotifyMessageRespVo>>> {
    let size = params.integer_or("size", 10)?;
    // Java `selectListLimitN` 对负数的 `limit` 抛 IllegalArgumentException（系统异常）
    let size =
        u64::try_from(size).map_err(|_| Error::internal(format!("size 不能为负数：{size}")))?;
    let list = service::get_unread_list(&ctx.db, &caller.tenant, caller.user.id, size).await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/get-unread-count",
    tag = "管理后台 - 我的站内信",
    summary = "获得当前用户的未读站内信数量",
    responses((status = 200, body = CommonResult<JsonLong>))
)]
async fn get_unread_count(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<JsonLong>> {
    let count = service::get_unread_count(&ctx.db, &caller.tenant, caller.user.id).await?;
    Ok(CommonResult::success(Some(JsonLong(count as i64))))
}
