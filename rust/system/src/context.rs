//! 模块共享的连接、配置与发送器（`State<Ctx>`）。

use std::sync::Arc;

use sea_orm::DatabaseConnection;
use yudao_framework::dict::Dicts;
use yudao_framework::mq::LocalEvent;
use yudao_framework::redis::RedisConnection;
use yudao_framework::sse::{SseConfig, SseMessageSender};
use yudao_framework::websocket::{WebSocketConfig, WebSocketMessageSender};
use yudao_module_infra::api::{SseSenderApi, WebSocketSenderApi};

use crate::{SystemConfig, dicts, mail, sms, social};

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
    pub(crate) mail_events: Arc<LocalEvent<mail::MailSendMessage>>,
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

    /// 组装上下文；验证码字体在这里加载，配置的字体文件读不了时返回错误（见 [`crate::CaptchaConfig`]）。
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
        let mut mail_events = LocalEvent::default();
        let mail_db = db.clone();
        mail_events.subscribe(move |message| mail::do_send_mail(mail_db.clone(), message));
        Ok(Self {
            mail_events: Arc::new(mail_events),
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

    /// HTTP 排空后等待已发布的进程内事件消费完毕。
    pub async fn wait_events(&self) {
        self.mail_events.wait().await;
    }

    /// Redis 连接，供 server 组装其它模块共用。
    pub fn redis(&self) -> &RedisConnection {
        &self.redis
    }
}
