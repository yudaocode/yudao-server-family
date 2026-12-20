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
mod dept;
mod dict;
mod entity;
mod enums;
mod error_code;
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

use std::sync::Arc;
use std::time::Duration;

use axum::Router;
use sea_orm::DatabaseConnection;
use yudao_framework::db::{SequenceTables, TableColumns};
use yudao_framework::dict::Dicts;
use yudao_framework::redis::RedisConnection;
use yudao_framework::security::Security;
use yudao_framework::sse::{SseConfig, SseMessageSender};
use yudao_framework::websocket::{WebSocketConfig, WebSocketMessageSender};
use yudao_module_infra::api::{SseSenderApi, WebSocketSenderApi};

/// System 模块的运行配置，对应 Java `yudao.*` 中本模块用到的项。
#[derive(Debug, Clone)]
pub struct SystemConfig {
    /// 登录是否校验验证码，对应 `yudao.captcha.enable`（默认 `true`）。
    pub captcha_enable: bool,
    /// 验证码生成与校验，对应 `aj.captcha.*`。
    pub captcha: CaptchaConfig,
    /// 短信验证码，对应 `yudao.sms-code.*`。
    pub sms_code: SmsCodeConfig,
    /// 仅供测试：短信渠道的请求全部改发到这个基地址（如 `http://127.0.0.1:8080`），路径、查询串、
    /// 请求头与签名不变。server 不从环境变量读取。
    pub sms_api_base_override: Option<String>,
    /// 仅供测试：社交平台（钉钉、企业微信、微信）的服务端请求全部改发到这个基地址，路径与查询串不变，`Host` 头保留
    /// 原域名。server 不从环境变量读取。
    pub social_api_base_override: Option<String>,
}

impl Default for SystemConfig {
    fn default() -> Self {
        Self {
            captcha_enable: true,
            captcha: CaptchaConfig::default(),
            sms_code: SmsCodeConfig::default(),
            sms_api_base_override: None,
            social_api_base_override: None,
        }
    }
}

/// 短信验证码配置，对应 Java `SmsCodeProperties`（`yudao.sms-code.*`）。
///
/// 时间与次数的默认值取 Java `application.yaml` 与 `SmsCodeProperties` 的默认值。验证码范围默认
/// `100000`–`999999`（6 位随机数）：Java `application.yaml` 为方便测试配成固定的 `9999`，不作为默认值。
#[derive(Debug, Clone)]
pub struct SmsCodeConfig {
    /// 过期时间，`expire-times`（10 分钟）。
    pub expire_times: Duration,
    /// 同一手机号、同一场景的发送间隔，`send-frequency`（1 分钟）。
    pub send_frequency: Duration,
    /// 每个手机号每日发送上限，`send-maximum-quantity-per-day`（10）。
    pub send_maximum_quantity_per_day: i32,
    /// 每个 IP 每日发送上限，`send-maximum-quantity-per-ip-per-day`（20）。
    pub send_maximum_quantity_per_ip_per_day: i32,
    /// 每个 IP 每小时发送上限，`send-maximum-quantity-per-ip-per-hour`（10）。
    pub send_maximum_quantity_per_ip_per_hour: i32,
    /// 每条验证码允许的错误次数，`validate-maximum-quantity`（5）。
    pub validate_maximum_quantity: i32,
    /// 验证码最小值（含），`begin-code`。
    pub begin_code: u32,
    /// 验证码最大值（含），`end-code`；位数决定验证码长度（左补 0）。
    pub end_code: u32,
}

impl Default for SmsCodeConfig {
    fn default() -> Self {
        Self {
            expire_times: Duration::from_secs(10 * 60),
            send_frequency: Duration::from_secs(60),
            send_maximum_quantity_per_day: 10,
            send_maximum_quantity_per_ip_per_day: 20,
            send_maximum_quantity_per_ip_per_hour: 10,
            validate_maximum_quantity: 5,
            begin_code: 100_000,
            end_code: 999_999,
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
    /// infra 的 WebSocket 发送（公告推送用）。默认开启，server 用 [`Ctx::with_websocket`] 换成共享实例。
    pub(crate) websocket: WebSocketSenderApi,
    /// infra 的 SSE 发送（公告推送用）。默认关闭，server 用 [`Ctx::with_sse`] 换成共享实例。
    pub(crate) sse: SseSenderApi,
    /// 短信渠道的 HTTP 客户端。
    pub(crate) sms_http: sms::SmsHttp,
    /// 社交平台的 HTTP 客户端。
    pub(crate) social_http: social::SocialHttp,
}

/// 代码生成的 Rust 业务模块经 `State<DatabaseConnection>` 取连接，不依赖具体的模块状态类型。
impl axum::extract::FromRef<Ctx> for DatabaseConnection {
    fn from_ref(ctx: &Ctx) -> Self {
        ctx.db.clone()
    }
}

/// 代码生成的 Rust 业务模块导出 Excel 的字典列经 `State<Option<Dicts>>` 取字典来源（本模块的字典表）。
impl axum::extract::FromRef<Ctx> for Option<Dicts> {
    fn from_ref(ctx: &Ctx) -> Self {
        Some(dicts(ctx))
    }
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
        let sms_http = sms::SmsHttp::new()
            .map_err(yudao_framework::Error::internal)?
            .with_base_override(config.sms_api_base_override.clone());
        let social_http = social::SocialHttp::new()
            .map_err(yudao_framework::Error::internal)?
            .with_base_override(config.social_api_base_override.clone());
        Ok(Self {
            db,
            redis,
            config: Arc::new(config),
            captcha,
            websocket: WebSocketSenderApi::new(WebSocketMessageSender::new(
                WebSocketConfig::default(),
                Vec::new(),
            )),
            sse: SseSenderApi::new(SseMessageSender::new(SseConfig::default())),
            sms_http,
            social_http,
        })
    }

    /// 换成 server 统一创建的 WebSocket 发送器，使公告推送与 `/infra/ws` 连接共用同一份会话。
    pub fn with_websocket(mut self, websocket: WebSocketSenderApi) -> Self {
        self.websocket = websocket;
        self
    }

    /// 换成 server 统一创建的 SSE 发送器，使公告推送与 SSE 连接共用同一份会话。
    pub fn with_sse(mut self, sse: SseSenderApi) -> Self {
        self.sse = sse;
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
