//! 短信：渠道、模板、日志、发送、渠道回调与验证码，对应 Java `SmsChannelController`、`SmsTemplateController`、
//! `SmsLogController`、`SmsCallbackController` 与 `SmsChannelServiceImpl`、`SmsTemplateServiceImpl`、
//! `SmsLogServiceImpl`、`SmsSendServiceImpl`、`SmsCodeServiceImpl`。
//!
//! 渠道、模板、日志、验证码四张表都忽略租户（`@TenantIgnore`）。Java 按编码缓存模板（`sms_template:{code}`，
//! 1 小时），渠道客户端缓存在进程内；这里每次查库并按当前配置创建客户端，修改立即生效。

mod client;
pub(crate) mod code;
mod dto;
pub(crate) mod handler;
mod service;

pub(crate) use client::SmsHttp;
pub(crate) use handler::admin_router;
