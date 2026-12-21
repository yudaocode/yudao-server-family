"""对应 Java yudao-spring-boot-starter-mq 在 System、Infra 里的用法：首版只有进程内总线（LocalBus）。

Redis Stream / Pub/Sub、Kafka、RabbitMQ、RocketMQ 的适配按需再做（不引入 MQ 的 SDK）。
现状：短信、邮件的后台发送（Java SmsProducer/SmsSendConsumer、MailProducer/MailSendConsumer）在 system/sms、
system/mail 里各自实现，带停机等待的专门语义，未迁到这里；新模块需要进程内异步消息时用本包。
"""

from app.framework.mq.local import Handler, LocalBus

__all__ = ["Handler", "LocalBus"]
