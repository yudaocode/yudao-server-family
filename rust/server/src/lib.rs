//! 服务组装：读取配置、连接数据库与 Redis、检查表结构、合并各模块路由。

pub mod config;
mod openapi;

use axum::Router;
use axum::extract::DefaultBodyLimit;
use axum::middleware::{from_fn, from_fn_with_state};
use sea_orm::DatabaseConnection;
use tower_http::cors::{AllowHeaders, AllowMethods, AllowOrigin, CorsLayer};
use tower_http::trace::TraceLayer;
use yudao_framework::apilog::{ApiLog, api_log};
use yudao_framework::db::{SchemaCheckError, check_columns, check_sequences};
use yudao_framework::security;
use yudao_framework::sse::{SseConfig, SseMessageSender};
use yudao_framework::web::{MAX_REQUEST_BODY_BYTES, request_firewall};
use yudao_framework::websocket::{WebSocketConfig, WebSocketMessageSender};
use yudao_module_infra::api::{DbApiLogWriter, SseSenderApi, WebSocketSenderApi};
use yudao_module_infra::{CodegenBackend, CodegenSettings, InfraCtx, JobScheduler};
use yudao_module_system::Ctx;

/// 管理端接口前缀，对应 Java `yudao.web.admin-api.prefix`。
const ADMIN_API_PREFIX: &str = "/admin-api";

/// 用户 App 端接口前缀，对应 Java `yudao.web.app-api.prefix`。
const APP_API_PREFIX: &str = "/app-api";

/// 应用名，写入 API 日志，对应 Java `spring.application.name`。
const APPLICATION_NAME: &str = "yudao-server";

/// 组装开关。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Clone)]
pub struct AppOptions {
    /// 是否记录 API 访问日志，对应 Java `yudao.access-log.enable`（默认 true）；错误日志总是记录。
    pub access_log_enable: bool,
    /// 公开 OpenAPI JSON 文档，默认关闭。
    pub openapi_enable: bool,
    /// 是否通过 Redis 认领计划任务，默认关闭。
    pub job_cluster_enable: bool,
    /// WebSocket，对应 Java `yudao.websocket.*`（默认开启）。
    pub websocket: WebSocketConfig,
    /// SSE，对应 Java `yudao.sse.*`（默认关闭）。
    pub sse: SseConfig,
    /// 本服务的数据库连接串，数据源配置里作为编号 0 的主库展示；`None` 时列表不含主库。
    pub database_url: Option<String>,
    /// 字段加密密钥，对应 Java `mybatis-plus.encryptor.password`。
    pub encryptor_password: String,
    /// 代码生成的后端语言（默认 Rust 原生代码）。
    pub codegen_backend: CodegenBackend,
}

impl Default for AppOptions {
    fn default() -> Self {
        Self {
            access_log_enable: true,
            openapi_enable: false,
            job_cluster_enable: false,
            websocket: WebSocketConfig::default(),
            sse: SseConfig::default(),
            database_url: None,
            encryptor_password: yudao_framework::db::encrypt::DEFAULT_ENCRYPTOR_PASSWORD.to_owned(),
            codegen_backend: CodegenBackend::default(),
        }
    }
}

/// 组装好的应用：HTTP 路由、定时任务调度器与 WebSocket、SSE 发送器。调度器与发送器的总线连接
/// （[`WebSocketMessageSender::start`]、[`SseMessageSender::start`]）由调用方决定是否启动。
pub struct App {
    pub router: Router,
    pub scheduler: JobScheduler,
    pub websocket: WebSocketMessageSender,
    pub sse: SseMessageSender,
    /// 停机时经 [`ApiLog::wait`] 等待独立执行的写请求与日志写入。
    pub api_log: ApiLog,
}

/// 组装 HTTP 路由，不启动定时任务调度。
pub fn app(ctx: Ctx, options: AppOptions) -> Router {
    assemble(ctx, options).router
}

/// 组装应用。由外到内：Trace、CORS、API 日志、认证（对应 Java 过滤器链顺序），
/// 未匹配的地址按登录状态返回 401/404。WebSocket（`/infra/ws`）与 SSE 不带 `/admin-api` 前缀。
pub fn assemble(ctx: Ctx, options: AppOptions) -> App {
    let docs = openapi::router(&options);
    let websocket = WebSocketMessageSender::new(
        options.websocket.clone(),
        yudao_module_infra::websocket_listeners(),
    );
    let sse = SseMessageSender::new(options.sse.clone());
    let ctx = ctx
        .with_websocket(WebSocketSenderApi::new(websocket.clone()))
        .with_sse(SseSenderApi::new(sse.clone()));
    let db = ctx.db().clone();
    let infra = InfraCtx::new(
        db.clone(),
        ctx.redis().clone(),
        websocket.clone(),
        sse.clone(),
        yudao_module_system::job_handlers(&ctx),
        options.job_cluster_enable,
    )
    .with_data_source(
        options.database_url.clone(),
        options.encryptor_password.clone(),
    )
    .with_dicts(yudao_module_system::dicts(&ctx))
    .with_codegen(CodegenSettings {
        backend: options.codegen_backend,
        ..CodegenSettings::default()
    });
    let scheduler = infra.scheduler().clone();
    let security = yudao_module_system::security(ctx.clone());
    let router = Router::new()
        .nest(
            ADMIN_API_PREFIX,
            yudao_module_system::admin_router(ctx.clone()),
        )
        .nest(APP_API_PREFIX, yudao_module_system::app_router(ctx))
        .nest(ADMIN_API_PREFIX, yudao_module_infra::admin_router(infra))
        .merge(docs)
        .merge(websocket.router())
        .merge(sse.router())
        .method_not_allowed_fallback(security::method_not_allowed)
        .fallback(security::fallback);
    let api_logger = ApiLog::new(
        DbApiLogWriter(db),
        options.access_log_enable,
        APPLICATION_NAME,
    );
    let router = security::authenticate_layer(router, security)
        .layer(DefaultBodyLimit::max(MAX_REQUEST_BODY_BYTES))
        .layer(from_fn_with_state(api_logger.clone(), api_log))
        .layer(cors())
        .layer(TraceLayer::new_for_http().make_span_with(request_span))
        .layer(from_fn(request_firewall));
    App {
        router,
        scheduler,
        websocket,
        sse,
        api_log: api_logger,
    }
}

/// 请求 span 只记方法与路径，不记查询串（`?token=`、`?refreshToken=` 等凭据可能出现在查询串里）。
fn request_span(request: &axum::http::Request<axum::body::Body>) -> tracing::Span {
    tracing::debug_span!(
        "request",
        method = %request.method(),
        path = %request.uri().path(),
        version = ?request.version(),
    )
}

/// 跨域，对应 Java `YudaoWebAutoConfiguration#corsFilterBean`（最先执行）：
/// 任意来源回显 `Origin` 并允许携带凭证，预检回显请求的方法和请求头，不设 `Max-Age`；
/// 预检请求直接返回 200 空响应，不进入认证。
fn cors() -> CorsLayer {
    CorsLayer::new()
        .allow_origin(AllowOrigin::mirror_request())
        .allow_credentials(true)
        .allow_methods(AllowMethods::mirror_request())
        .allow_headers(AllowHeaders::mirror_request())
}

/// 启动时只读检查各模块所需的表和列，以及 PostgreSQL 共用主键序列已越过各表已用的主键。
pub async fn check_schema(db: &DatabaseConnection) -> Result<(), SchemaCheckError> {
    let mut tables = yudao_module_system::required_tables();
    tables.extend(yudao_module_infra::required_tables());
    check_columns(db, &tables).await?;
    check_sequences(db, &yudao_module_system::required_sequences()).await
}
