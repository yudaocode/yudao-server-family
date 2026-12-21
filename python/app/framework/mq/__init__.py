"""对应 Java yudao-spring-boot-starter-mq 在 System、Infra 里的用法：默认进程内事件（LocalBus）。

WebSocket、SSE 通过 broadcast 选择跨实例广播。
邮件在 INIT 日志提交后发布发送事件，以独立的 LocalBus 等待邮件排空。短信仍由 system/sms 管理后台发送。
"""

from app.framework.mq.local import Handler, LocalBus

__all__ = ["Handler", "LocalBus"]
