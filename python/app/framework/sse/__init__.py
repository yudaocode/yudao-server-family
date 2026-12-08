"""服务端推送（Java yudao-spring-boot-starter-websocket 的 framework.sse，规则同 Go 参照 `internal/framework/sse`）：
`/infra/sse/connect` 建立 text/event-stream 长连接，`/infra/sse/close` 关闭自己的连接，按用户与租户投递消息、定时心跳。
只有 local 发送者（进程内投递）。"""
