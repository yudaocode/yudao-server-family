//! SSE 帧的编码，对应 Java `SseEventEncoder`。

use axum::response::sse::Event;
use serde::Serialize;

use crate::common::util::json::JsonLong;
use crate::websocket::BusMessage;

/// SSE 业务帧的 data，字段顺序同 Java。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct SseData<'a> {
    r#type: Option<&'a str>,
    content: Option<&'a str>,
    event_id: Option<&'a str>,
    timestamp: Option<JsonLong>,
}

/// Java `SseEventEncoder#sanitizeField`：去掉回车换行。
fn sanitize_field(value: &str) -> String {
    value
        .chars()
        .filter(|ch| *ch != '\r' && *ch != '\n')
        .collect()
}

/// 一条业务消息编码后的帧，每条连接各取一份 [`Event`]。
///
/// Java `SseEventEncoder#encodeMessage`：事件名为空白时用 `message`，事件编号为空时不写 `id`。
pub(super) struct MessageEvent {
    name: String,
    id: Option<String>,
    data: String,
}

impl MessageEvent {
    pub(super) fn encode(message: &BusMessage) -> Self {
        let data = serde_json::to_string(&SseData {
            r#type: message.message_type.as_deref(),
            content: message.message_content.as_deref(),
            event_id: message.event_id.as_deref(),
            timestamp: message.timestamp.map(JsonLong),
        })
        .unwrap_or_default();
        let name = message
            .message_type
            .as_deref()
            .map(sanitize_field)
            .filter(|name| !name.trim().is_empty())
            .unwrap_or_else(|| "message".to_owned());
        // 总线上的编号可能带空字符，axum 写 `id` 时会拒绝，一并去掉
        let id = message
            .event_id
            .as_deref()
            .map(|id| sanitize_field(id).replace('\0', ""))
            .filter(|id| !id.is_empty());
        Self { name, id, data }
    }

    pub(super) fn event(&self) -> Event {
        // 字段顺序同 Java：event、id、data
        let mut event = Event::default().event(&self.name);
        if let Some(id) = &self.id {
            event = event.id(id);
        }
        event.data(&self.data)
    }
}

/// `close` 事件的 data，对应 Java `SseEventEncoder#encodeClose`：字段顺序 `reason`、`reconnect`、
/// `message`，文案取 `SseCloseReasonEnum` 的描述（Vue3 `infra/sse` 页面直接展示 `message`）。
pub(super) fn close_data(reason: &str, reconnect: bool) -> String {
    #[derive(Serialize)]
    struct CloseData<'a> {
        reason: &'a str,
        reconnect: bool,
        message: &'a str,
    }
    let message = match reason {
        "REPLACED" => "同一客户端重新连接，旧连接被替换",
        "CLIENT_CLOSE" => "客户端主动关闭",
        "SHUTDOWN" => "服务端停机，请重连其它节点",
        _ => "访问令牌已失效，请重新登录",
    };
    serde_json::to_string(&CloseData {
        reason,
        reconnect,
        message,
    })
    .unwrap_or_default()
}

pub(super) fn close_event(reason: &str, reconnect: bool) -> Event {
    Event::default()
        .event("close")
        .data(close_data(reason, reconnect))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `close` 事件的 data 与 Java `SseEventEncoder#encodeClose` 逐字节一致（字段顺序、
    /// `SseCloseReasonEnum` 的 reconnect 与描述）。
    #[test]
    fn close_data_matches_java() {
        let cases = [
            (
                "REPLACED",
                false,
                r#"{"reason":"REPLACED","reconnect":false,"message":"同一客户端重新连接，旧连接被替换"}"#,
            ),
            (
                "CLIENT_CLOSE",
                false,
                r#"{"reason":"CLIENT_CLOSE","reconnect":false,"message":"客户端主动关闭"}"#,
            ),
            (
                "SHUTDOWN",
                true,
                r#"{"reason":"SHUTDOWN","reconnect":true,"message":"服务端停机，请重连其它节点"}"#,
            ),
            (
                "TOKEN_INVALID",
                false,
                r#"{"reason":"TOKEN_INVALID","reconnect":false,"message":"访问令牌已失效，请重新登录"}"#,
            ),
        ];
        for (reason, reconnect, expected) in cases {
            assert_eq!(close_data(reason, reconnect), expected);
        }
    }
}
