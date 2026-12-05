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
//!
//! `system_post`、`system_user_post`、`system_user_role` 继承 `BaseDO` 但没有 `@TenantIgnore`，
//! Java 租户拦截器照样按 `tenant_id` 过滤，这里同样按租户隔离。
//!
//! 其余带 `tenant_id` 列的表（Java `TenantBaseDO`）由各 repo 显式加租户条件，见各 repo 文档。

mod area;
mod auth;
mod captcha;
mod dept;
mod dict;
mod entity;
mod enums;
mod error_code;
mod job;
mod logger;
mod mail;
mod notice;
mod notify;
mod oauth2;
mod permission;
mod security_backend;
mod support;
mod tenant;
mod user;

use std::sync::Arc;

use axum::Router;
use sea_orm::DatabaseConnection;
use yudao_framework::db::TableColumns;
use yudao_framework::dict::Dicts;
use yudao_framework::push::{PushConfig, PushHub};
use yudao_framework::redis::RedisConnection;
use yudao_framework::security::Security;

/// System 模块的运行配置，对应 Java `yudao.*` 中本模块用到的项。
#[derive(Debug, Clone)]
pub struct SystemConfig {
    /// 登录是否校验验证码，对应 `yudao.captcha.enable`（默认 `true`）。
    pub captcha_enable: bool,
    /// 验证码生成与校验，对应 `aj.captcha.*`。
    pub captcha: CaptchaConfig,
}

impl Default for SystemConfig {
    fn default() -> Self {
        Self {
            captcha_enable: true,
            captcha: CaptchaConfig::default(),
        }
    }
}

pub use job::job_handlers;
pub use yudao_framework::captcha::{CaptchaConfig, CaptchaMode, CaptchaType};

/// 模块共享的连接与配置，handler 经 `State<Ctx>` 取得。
#[derive(Clone)]
pub struct Ctx {
    pub(crate) db: DatabaseConnection,
    pub(crate) redis: RedisConnection,
    pub(crate) config: Arc<SystemConfig>,
    pub(crate) captcha: Arc<yudao_framework::captcha::CaptchaAssets>,
    /// WebSocket / SSE 推送（公告推送用）。默认只开 WebSocket，server 用 [`Ctx::with_push`] 换成共享实例。
    pub(crate) push: PushHub,
}

impl Ctx {
    /// 数据库连接，供 server 组装其它模块共用。
    pub fn db(&self) -> &DatabaseConnection {
        &self.db
    }

    /// 组装上下文；验证码字体在这里加载，配置的字体文件读不了时返回错误（见 [`CaptchaConfig`]）。
    pub fn new(
        db: DatabaseConnection,
        redis: RedisConnection,
        config: SystemConfig,
    ) -> yudao_framework::Result<Self> {
        let captcha = Arc::new(yudao_framework::captcha::CaptchaAssets::load(
            &config.captcha,
        )?);
        Ok(Self {
            db,
            redis,
            config: Arc::new(config),
            captcha,
            push: PushHub::new(PushConfig::default(), Vec::new()),
        })
    }

    /// 换成 server 统一创建的推送中心，使公告推送与 `/infra/ws`、SSE 连接共用同一份会话。
    pub fn with_push(mut self, push: PushHub) -> Self {
        self.push = push;
        self
    }

    /// Redis 连接，供 server 组装其它模块共用。
    pub fn redis(&self) -> &RedisConnection {
        &self.redis
    }
}

/// 管理端路由，由 server 挂到 `/admin-api` 下。各分组自带登录与租户规则（`Access`）。
pub fn admin_router(ctx: Ctx) -> Router {
    Router::new()
        .merge(tenant::admin_router())
        .merge(auth::admin_router())
        .merge(captcha::admin_router())
        .merge(dept::admin_router())
        .merge(dict::admin_router())
        .merge(user::admin_router())
        .merge(logger::admin_router())
        .merge(permission::admin_router())
        .merge(area::admin_router())
        .merge(notice::admin_router())
        .merge(notify::admin_router())
        .merge(mail::admin_router())
        .with_state(ctx)
}

/// 认证、权限、租户校验的实现，由 server 装到全局认证层。
pub fn security(ctx: Ctx) -> Security {
    Security::new(security_backend::SystemSecurity(ctx))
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
    ]
}
