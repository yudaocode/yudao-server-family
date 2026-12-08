"""对应 Java yudao-spring-boot-starter-websocket 的 framework.websocket（9be291b8，规则同 Go 参照
`internal/framework/websocket`）：`/infra/ws` 的握手、会话管理、JSON 消息分发，以及进程内的发送
（yudao.websocket.sender-type=local）。业务方经 infra 的发送入口使用。"""
