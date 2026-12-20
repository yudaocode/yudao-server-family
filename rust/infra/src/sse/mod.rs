//! SSE 辅助接口，对应 Java `module.infra.controller.admin.sse.SseController`。
//! 连接管理在 `yudao_framework::sse`。

use axum::Router;
use axum::extract::State;
use axum::routing::{get, post};
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::Result;
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::validation::{Violations, length, not_empty};
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::sse::disabled;
use yudao_framework::web::ValidatedJson;

use crate::InfraCtx;
use crate::websocket::DemoReceiveMessage;

/// SSE 演示消息类型，对应 Java `SseController.DEMO_MESSAGE_TYPE`。
const DEMO_SSE_MESSAGE_TYPE: &str = "demo-sse-test";

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/infra/sse/get-config", get(get_sse_config))
            .route(
                "/infra/sse/send-demo",
                permission(post(send_demo_message), "infra:sse:send"),
            ),
    )
}

/// Java `SseConfigRespVO`：SSE 未开启时路径与间隔为 null。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct SseConfigRespVo {
    sse_enabled: bool,
    sse_path: Option<String>,
    sse_heartbeat_interval: Option<JsonLong>,
    sse_retry_interval: Option<JsonLong>,
    websocket_enabled: bool,
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/sse/get-config",
    tag = "管理后台 - SSE",
    summary = "获得 SSE 配置"
)]
async fn get_sse_config(State(ctx): State<InfraCtx>) -> Result<CommonResult<SseConfigRespVo>> {
    let config = ctx.sse.config();
    let sse = config.enable;
    Ok(CommonResult::success(Some(SseConfigRespVo {
        sse_enabled: sse,
        sse_path: sse.then(|| config.path.clone()),
        sse_heartbeat_interval: sse
            .then_some(JsonLong(config.heartbeat_interval.as_millis() as i64)),
        sse_retry_interval: sse.then_some(JsonLong(config.retry_interval.as_millis() as i64)),
        websocket_enabled: ctx.websocket.config().enable,
    })))
}

/// Java `SseDemoSendReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct SseDemoSendReqVo {
    to_user_id: Option<i64>,
    text: Option<String>,
}

impl Validate for SseDemoSendReqVo {
    fn validate(&self) -> std::result::Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("text", not_empty(self.text.as_deref()), "消息内容不能为空")
            .check(
                "text",
                length(self.text.as_deref(), 0, 500),
                "消息内容不能超过 500 个字符",
            );
        v.finish()
    }
}

#[utoipa::path(post, path = "/admin-api/infra/sse/send-demo", tag = "管理后台 - SSE", summary = "发送 SSE 演示消息", request_body = SseDemoSendReqVo)]
async fn send_demo_message(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SseDemoSendReqVo>,
) -> Result<CommonResult<String>> {
    if !ctx.sse.config().enable {
        return Err(disabled());
    }
    let content = DemoReceiveMessage {
        from_user_id: JsonLong(caller.user.id),
        text: req.text,
        single: req.to_user_id.is_some(),
    };
    let content = serde_json::to_string(&content).map_err(yudao_framework::Error::internal)?;
    let event_id = ctx
        .sse
        .send(
            user_type::ADMIN,
            req.to_user_id,
            caller.tenant.required_id("发送 SSE 消息")?,
            DEMO_SSE_MESSAGE_TYPE,
            content,
        )
        .await?;
    Ok(CommonResult::success(event_id))
}
