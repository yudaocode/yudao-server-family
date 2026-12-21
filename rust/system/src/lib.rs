//! 芋道 System（系统管理）模块。
//!
//! # 忽略租户的表
//!
//! 对应 Java 标注 `@TenantIgnore` 的实体，查询不加租户条件：
//!
//! - `system_tenant`：Java `TenantDO` 标注 `@TenantIgnore`，表本身没有 `tenant_id` 列。
//! - `system_tenant_package`：Java `TenantPackageDO` 标注 `@TenantIgnore`。
//! - `system_menu`：Java `MenuDO` 标注 `@TenantIgnore`。
//! - `system_dict_type`、`system_dict_data`：Java `DictTypeDO`、`DictDataDO` 标注 `@TenantIgnore`。
//! - `system_oauth2_client`：Java `OAuth2ClientDO` 标注 `@TenantIgnore`。
//! - `system_notify_template`：Java `NotifyTemplateDO` 标注 `@TenantIgnore`。
//! - `system_mail_account`、`system_mail_template`、`system_mail_log`：Java `MailAccountDO`、
//!   `MailTemplateDO`、`MailLogDO` 标注 `@TenantIgnore`，表本身没有 `tenant_id` 列。
//! - `system_sms_channel`、`system_sms_template`、`system_sms_log`：Java `SmsChannelDO`、`SmsTemplateDO`、
//!   `SmsLogDO` 标注 `@TenantIgnore`，表本身没有 `tenant_id` 列。
//! - `system_sms_code`：Java `SmsCodeDO` 标注 `@TenantIgnore`，发送间隔与每日条数按手机号跨租户查询；表有
//!   `tenant_id` 列（默认 0），Rust 写入签发租户，校验与认领时要求租户一致（`sms::code`）。
//!
//! `system_post`、`system_user_post`、`system_user_role`、`system_social_user`、`system_social_user_bind`
//! 继承 `BaseDO` 但没有 `@TenantIgnore`，
//! Java 租户拦截器照样按 `tenant_id` 过滤，这里同样按租户隔离。
//!
//! 其余带 `tenant_id` 列的表（Java `TenantBaseDO`）由各 repo 显式加租户条件，见各 repo 文档。

mod auth;
mod captcha;
mod config;
mod context;
mod dept;
mod dict;
mod entity;
mod enums;
mod ip;
mod job;
mod logger;
mod mail;
mod notice;
mod notify;
mod oauth2;
mod permission;
mod post;
mod security;
mod sms;
mod social;
mod support;
mod tenant;
mod user;

use axum::Router;
use yudao_framework::db::{SequenceTables, TableColumns};
use yudao_framework::dict::Dicts;
use yudao_framework::security::Security;

pub use config::{SmsCodeConfig, SystemConfig};
pub use context::Ctx;
pub use job::job_handlers;
pub use yudao_framework::captcha::{CaptchaConfig, CaptchaMode, CaptchaType};

/// 管理端路由，由 server 挂到 `/admin-api` 下。各分组自带登录与租户规则（`Access`）。
pub fn admin_router(ctx: Ctx) -> Router {
    Router::new()
        .merge(tenant::admin_router())
        .merge(auth::admin_router())
        .merge(captcha::admin_router())
        .merge(dept::admin_router())
        .merge(post::admin_router())
        .merge(dict::admin_router())
        .merge(user::admin_router())
        .merge(logger::admin_router())
        .merge(permission::admin_router())
        .merge(ip::admin_router())
        .merge(notice::admin_router())
        .merge(notify::admin_router())
        .merge(mail::admin_router())
        .merge(sms::admin_router())
        .merge(social::admin_router())
        .merge(oauth2::admin_router())
        .with_state(ctx)
}

/// 用户 App 端路由，由 server 挂到 `/app-api` 下（Java `controller/app`）。
pub fn app_router(ctx: Ctx) -> Router {
    Router::new()
        .merge(ip::app_router())
        .merge(dict::app_router())
        .merge(tenant::app_router())
        .with_state(ctx)
}

/// 认证、权限、租户校验的实现，由 server 装到全局认证层。
pub fn security(ctx: Ctx) -> Security {
    Security::new(security::SystemSecurity(ctx))
}

/// 字典数据来源，由 server 注入到 infra（Excel 导出的字典列）。
pub fn dicts(ctx: &Ctx) -> Dicts {
    Dicts::new(dict::SystemDictDataApi(ctx.db.clone()))
}

/// 本模块读写的表和列，供 server 启动时只读检查。
pub fn required_tables() -> Vec<TableColumns> {
    use entity::*;
    vec![
        TableColumns::of(tenant::Entity).with_soft_delete(),
        TableColumns::of(tenant_package::Entity).with_soft_delete(),
        TableColumns::of(user::Entity).with_soft_delete(),
        TableColumns::of(role::Entity).with_soft_delete(),
        TableColumns::of(menu::Entity).with_soft_delete(),
        TableColumns::of(user_role::Entity).with_soft_delete(),
        TableColumns::of(role_menu::Entity).with_soft_delete(),
        TableColumns::of(oauth2_access_token::Entity).with_soft_delete(),
        TableColumns::of(oauth2_refresh_token::Entity).with_soft_delete(),
        TableColumns::of(oauth2_client::Entity).with_soft_delete(),
        TableColumns::of(oauth2_code::Entity).with_soft_delete(),
        TableColumns::of(login_log::Entity).with_soft_delete(),
        TableColumns::of(operate_log::Entity).with_soft_delete(),
        TableColumns::of(dept::Entity).with_soft_delete(),
        TableColumns::of(post::Entity).with_soft_delete(),
        TableColumns::of(user_post::Entity).with_soft_delete(),
        TableColumns::of(dict_type::Entity).with_soft_delete(),
        TableColumns::of(dict_data::Entity).with_soft_delete(),
        TableColumns::of(notice::Entity).with_soft_delete(),
        TableColumns::of(notify_template::Entity).with_soft_delete(),
        TableColumns::of(notify_message::Entity).with_soft_delete(),
        TableColumns::of(mail_account::Entity).with_soft_delete(),
        TableColumns::of(mail_template::Entity).with_soft_delete(),
        TableColumns::of(mail_log::Entity).with_soft_delete(),
        TableColumns::of(sms_channel::Entity).with_soft_delete(),
        TableColumns::of(sms_template::Entity).with_soft_delete(),
        TableColumns::of(sms_log::Entity).with_soft_delete(),
        TableColumns::of(sms_code::Entity).with_soft_delete(),
        TableColumns::of(social_client::Entity).with_soft_delete(),
        TableColumns::of(social_user::Entity).with_soft_delete(),
        TableColumns::of(social_user_bind::Entity).with_soft_delete(),
    ]
}

/// 本模块在 PostgreSQL 下需要启动时只读检查的序列：令牌共用序列（落后时拒绝启动），以及租户序列。
///
/// 原样导入根 SQL 后 `system_tenant_seq` 从 167 开始，而种子 `system_role` 已有 `tenant_id` 为 167～172
/// 的角色（`system_tenant` 只到 166），首次创建租户报「已经存在名为【租户管理员】的角色」，同 Java；这里只记警告、
/// 照常启动，提示部署方执行 `rust/deploy/postgresql-after-import.sql`（rust/AGENTS.md 第 8 节）。
pub fn required_sequences() -> Vec<SequenceTables> {
    use entity::{role, tenant};
    use sea_orm::EntityName;
    let mut sequences = oauth2::token::required_sequences();
    sequences.push(SequenceTables {
        sequence: "system_tenant_seq",
        columns: vec![
            (tenant::Entity.table_name(), "id"),
            (role::Entity.table_name(), "tenant_id"),
        ],
        warn_only: true,
    });
    sequences
}
