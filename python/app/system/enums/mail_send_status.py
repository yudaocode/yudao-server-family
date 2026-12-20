"""邮件发送状态，对应 Java MailSendStatusEnum。"""

from __future__ import annotations

MAIL_SEND_STATUS_INIT = 0  # 初始化
MAIL_SEND_STATUS_SUCCESS = 10  # 发送成功
MAIL_SEND_STATUS_FAILURE = 20  # 发送失败
MAIL_SEND_STATUS_IGNORE = 30  # 忽略，即不发送
