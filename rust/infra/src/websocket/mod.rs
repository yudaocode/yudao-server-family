//! WebSocket 演示监听器，对应 Java `module.infra.websocket.DemoWebSocketMessageListener`。
//! 连接管理在 `yudao_framework::websocket`。

mod demo;

use std::sync::Arc;

use yudao_framework::websocket::WebSocketMessageListener;

pub(crate) use demo::DemoReceiveMessage;

/// 本模块提供的 WebSocket 监听器，由 server 创建 [`yudao_framework::websocket::WebSocketMessageSender`] 时传入。
pub fn listeners() -> Vec<Arc<dyn WebSocketMessageListener>> {
    vec![Arc::new(demo::DemoWebSocketMessageListener)]
}
