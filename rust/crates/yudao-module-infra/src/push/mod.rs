//! WebSocket 演示监听器与 SSE 辅助接口，对应 Java `DemoWebSocketMessageListener` 与
//! `module.infra.controller.admin.sse.SseController`。连接管理在 `yudao_framework::push`。

use std::sync::Arc;

use axum::Router;
use axum::extract::State;
use axum::routing::{get, post};
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::Result;
use yudao_framework::json::JsonLong;
use yudao_framework::push::{Connection, PushHub, WsListener, sse_disabled};
use yudao_framework::security::{Access, Caller, permission, user_type};
use yudao_framework::validation::{Violations, length, not_empty};
use yudao_framework::web::{CommonResult, ValidatedJson, parse_json_body};

use crate::InfraCtx;

/// SSE 演示消息类型，对应 Java `SseController.DEMO_MESSAGE_TYPE`。
const DEMO_SSE_MESSAGE_TYPE: &str = "demo-sse-test";

/// Java `DemoReceiveMessage`。
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct DemoReceiveMessage {
    from_user_id: JsonLong,
    text: Option<String>,
    single: bool,
}

/// Java `DemoSendMessage`。
#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DemoSendMessage {
    to_user_id: Option<i64>,
    text: Option<String>,
}

/// 处理 `demo-message-send`：指定 `toUserId` 时单发，否则发给同租户的全部管理员。
struct DemoWsListener;

impl WsListener for DemoWsListener {
    fn message_type(&self) -> &'static str {
        "demo-message-send"
    }

    fn on_message(&self, hub: &PushHub, from: &Connection, content: &str) {
        // 与 Java Jackson 一样宽松：前端群发时 `toUserId` 传空串，按 null 处理
        let Ok(message) = parse_json_body::<DemoSendMessage>(content.as_bytes()) else {
            tracing::warn!(content, "[onMessage] demo-message-send 内容不是合法的 JSON");
            return;
        };
        let reply = DemoReceiveMessage {
            from_user_id: JsonLong(from.user_id),
            text: message.text,
            single: message.to_user_id.is_some(),
        };
        let Ok(reply) = serde_json::to_string(&reply) else {
            return;
        };
        // 总线发送器需要等待发布结果，不阻塞读取客户端帧；失败只记日志（Java 监听器异常同样只记日志）
        let hub = hub.clone();
        let tenant_id = from.tenant_id;
        tokio::spawn(async move {
            if let Err(error) = hub
                .ws_send(
                    user_type::ADMIN,
                    message.to_user_id,
                    tenant_id,
                    "demo-message-receive",
                    reply,
                )
                .await
            {
                tracing::warn!(%error, "[onMessage] demo-message-receive 发送失败");
            }
        });
    }
}

/// 本模块提供的 WebSocket 监听器，由 server 创建 [`PushHub`] 时传入。
pub fn ws_listeners() -> Vec<Arc<dyn WsListener>> {
    vec![Arc::new(DemoWsListener)]
}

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
    let config = ctx.push.config();
    let sse = config.sse_enable;
    Ok(CommonResult::success(Some(SseConfigRespVo {
        sse_enabled: sse,
        sse_path: sse.then(|| config.sse_path.clone()),
        sse_heartbeat_interval: sse
            .then_some(JsonLong(config.sse_heartbeat_interval.as_millis() as i64)),
        sse_retry_interval: sse.then_some(JsonLong(config.sse_retry_interval.as_millis() as i64)),
        websocket_enabled: config.websocket_enable,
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
    if !ctx.push.config().sse_enable {
        return Err(sse_disabled());
    }
    let content = DemoReceiveMessage {
        from_user_id: JsonLong(caller.user.id),
        text: req.text,
        single: req.to_user_id.is_some(),
    };
    let content = serde_json::to_string(&content).map_err(yudao_framework::Error::internal)?;
    let event_id = ctx
        .push
        .sse_send(
            user_type::ADMIN,
            req.to_user_id,
            caller.tenant.required_id("发送 SSE 消息")?,
            DEMO_SSE_MESSAGE_TYPE,
            content,
        )
        .await?;
    Ok(CommonResult::success(event_id))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn demo_message_accepts_empty_to_user_id() {
        let message: DemoSendMessage = parse_json_body(br#"{"text":"hi","toUserId":""}"#).unwrap();
        assert_eq!(message.to_user_id, None);
        let message: DemoSendMessage =
            parse_json_body(br#"{"text":"hi","toUserId":"12"}"#).unwrap();
        assert_eq!(message.to_user_id, Some(12));
    }
}
