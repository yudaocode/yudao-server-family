//! 邮件：账号、模板、日志与发送，对应 Java `MailAccountController`、`MailTemplateController`、
//! `MailLogController` 与 `MailAccountServiceImpl`、`MailTemplateServiceImpl`、`MailLogServiceImpl`、
//! `MailSendServiceImpl`。
//!
//! 三张表都忽略租户（`@TenantIgnore`）。Java 按编号缓存账号（`mail_account:{id}`）、按编码缓存模板
//! （`mail_template:{code}`，1 小时）；这里每次查库，修改立即生效。

mod dto;
mod format;
pub(crate) mod handler;
mod sender;
mod service;

pub(crate) use handler::admin_router;
pub(crate) use sender::MailSendMessage;
pub(crate) use service::do_send_mail;
