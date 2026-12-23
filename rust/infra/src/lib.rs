//! 芋道 Infra（基础设施）模块：参数配置、文件、API 访问与错误日志、定时任务、Redis 监控、SSE 演示、数据源配置、代码生成。
//!
//! # 忽略租户的表
//!
//! - `infra_config`、`infra_file`、`infra_file_config`、`infra_file_content`：Java 对应 DO 标注
//!   `@TenantIgnore`，表本身没有 `tenant_id` 列。
//! - `infra_job`、`infra_job_log`：Java `JobDO`、`JobLogDO` 标注 `@TenantIgnore`，表没有 `tenant_id` 列。
//! - `infra_data_source_config`：Java `DataSourceConfigDO` 标注 `@TenantIgnore`，表没有 `tenant_id` 列。
//! - `infra_codegen_table`、`infra_codegen_column`：Java `CodegenTableDO`、`CodegenColumnDO` 标注 `@TenantIgnore`，表没有 `tenant_id` 列。
//!
//! `infra_api_access_log`、`infra_api_error_log` 按租户隔离（查询带租户条件，写入取请求的租户，没有租户时为 0）。

pub mod api;
mod codegen;
mod config;
mod datasource;
mod entity;
mod enums;
mod file;
mod job;
mod logger;
mod redis;
mod sse;
mod websocket;

use axum::Router;
use sea_orm::DatabaseConnection;
use yudao_framework::db::TableColumns;
use yudao_framework::dict::Dicts;
use yudao_framework::job::JobHandlers;
use yudao_framework::redis::RedisConnection;
use yudao_framework::sse::SseMessageSender;
use yudao_framework::websocket::WebSocketMessageSender;

pub use codegen::{CodegenBackend, CodegenSettings};
pub use job::scheduler::JobScheduler;
pub use websocket::listeners as websocket_listeners;

/// 模块共享的连接，handler 经 `State<InfraCtx>` 取得。
#[derive(Clone)]
pub struct InfraCtx {
    pub(crate) db: DatabaseConnection,
    pub(crate) redis: RedisConnection,
    pub(crate) websocket: WebSocketMessageSender,
    pub(crate) sse: SseMessageSender,
    pub(crate) scheduler: JobScheduler,
    /// 本进程建过的文件存储器客户端。
    pub(crate) file_clients: file::FileClients,
    pub(crate) datasource: datasource::DataSourceSettings,
    /// 代码生成配置（对应 Java `yudao.codegen.*`）。
    pub(crate) codegen: std::sync::Arc<CodegenSettings>,
    /// 字典来源（Excel 导出的字典列），由 server 经 [`InfraCtx::with_dicts`] 注入 system 的实现。
    pub(crate) dicts: Option<Dicts>,
}

/// 代码生成的 Rust 业务模块经 `State<DatabaseConnection>` 取连接，不依赖具体的模块状态类型。
impl axum::extract::FromRef<InfraCtx> for DatabaseConnection {
    fn from_ref(ctx: &InfraCtx) -> Self {
        ctx.db.clone()
    }
}

/// 代码生成的 Rust 业务模块导出 Excel 的字典列经 `State<Option<Dicts>>` 取字典来源（没有注入时为 `None`）。
impl axum::extract::FromRef<InfraCtx> for Option<Dicts> {
    fn from_ref(ctx: &InfraCtx) -> Self {
        ctx.dicts.clone()
    }
}

impl InfraCtx {
    /// `handlers` 是其它模块提供的定时任务处理器；本模块的日志清理任务自动加入。
    pub fn new(
        db: DatabaseConnection,
        redis: RedisConnection,
        websocket: WebSocketMessageSender,
        sse: SseMessageSender,
        handlers: JobHandlers,
        job_cluster_enable: bool,
    ) -> Self {
        let mut all = job::clean::handlers(&db);
        all.extend(handlers);
        let scheduler =
            JobScheduler::new(db.clone(), all, job_cluster_enable.then(|| redis.clone()));
        Self {
            db,
            redis,
            websocket,
            sse,
            scheduler,
            file_clients: file::FileClients::default(),
            datasource: datasource::DataSourceSettings::default(),
            codegen: std::sync::Arc::new(CodegenSettings::default()),
            dicts: None,
        }
    }

    /// 注入字典来源。
    pub fn with_dicts(mut self, dicts: Dicts) -> Self {
        self.dicts = Some(dicts);
        self
    }

    /// 加载导出用的字典；没有注入字典来源时为系统异常（组装错误）。
    pub(crate) async fn dict_table(
        &self,
        dict_types: &[&str],
    ) -> yudao_framework::Result<yudao_framework::dict::DictTable> {
        let dicts = self
            .dicts
            .as_ref()
            .ok_or_else(|| yudao_framework::Error::internal("没有注入字典来源"))?;
        dicts.load(dict_types).await
    }

    /// 数据源配置：`master_url` 是本服务的数据库连接串（作为编号 0 的主库展示），
    /// `encryptor_password` 是密码字段的 AES 密钥（对应 Java `mybatis-plus.encryptor.password`）。
    pub fn with_data_source(
        mut self,
        master_url: Option<String>,
        encryptor_password: String,
    ) -> Self {
        self.datasource = datasource::DataSourceSettings {
            master_url,
            encryptor_password,
        };
        self
    }

    /// 代码生成配置，不调用时取 Java `application.yaml` 的默认值。
    pub fn with_codegen(mut self, settings: CodegenSettings) -> Self {
        self.codegen = std::sync::Arc::new(settings);
        self
    }

    /// 定时任务调度器，server 启动后调用 [`JobScheduler::start`]。
    pub fn scheduler(&self) -> &JobScheduler {
        &self.scheduler
    }
}

/// 管理端路由，由 server 挂到 `/admin-api` 下。
pub fn admin_router(ctx: InfraCtx) -> Router {
    Router::new()
        .merge(config::admin_router())
        .merge(file::admin_router())
        .merge(logger::admin_router())
        .merge(job::admin_router())
        .merge(redis::admin_router())
        .merge(sse::admin_router())
        .merge(datasource::admin_router())
        .merge(codegen::admin_router())
        .with_state(ctx)
}

/// 本模块读写的表和列，供 server 启动时只读检查。
pub fn required_tables() -> Vec<TableColumns> {
    use entity::*;
    vec![
        TableColumns::of(config::Entity).with_soft_delete(),
        TableColumns::of(file::Entity).with_soft_delete(),
        TableColumns::of(file_config::Entity).with_soft_delete(),
        TableColumns::of(file_content::Entity).with_soft_delete(),
        TableColumns::of(api_access_log::Entity).with_soft_delete(),
        TableColumns::of(api_error_log::Entity).with_soft_delete(),
        TableColumns::of(job::Entity).with_soft_delete(),
        TableColumns::of(job_log::Entity).with_soft_delete(),
        TableColumns::of(data_source_config::Entity).with_soft_delete(),
        TableColumns::of(codegen_table::Entity).with_soft_delete(),
        TableColumns::of(codegen_column::Entity).with_soft_delete(),
    ]
}

/// 已登记处理器的 OpenAPI 定义，路径、参数和模型来自各自的 utoipa 注解。
#[derive(utoipa::OpenApi)]
#[openapi(paths(
    codegen::handler::create_codegen_list,
    codegen::handler::delete_codegen,
    codegen::handler::delete_codegen_list,
    codegen::handler::download_codegen,
    codegen::handler::get_codegen_detail,
    codegen::handler::get_codegen_table_list,
    codegen::handler::get_codegen_table_page,
    codegen::handler::get_database_table_list,
    codegen::handler::preview_codegen,
    codegen::handler::sync_codegen_from_db,
    codegen::handler::update_codegen,
    config::handler::create_config,
    config::handler::delete_config,
    config::handler::delete_config_list,
    config::handler::export_config,
    config::handler::get_config,
    config::handler::get_config_key,
    config::handler::get_config_page,
    config::handler::update_config,
    datasource::handler::create,
    datasource::handler::delete_list,
    datasource::handler::delete_one,
    datasource::handler::get_one,
    datasource::handler::list,
    datasource::handler::update,
    file::handler::create_file,
    file::handler::create_file_config,
    file::handler::delete_file,
    file::handler::delete_file_config,
    file::handler::delete_file_config_list,
    file::handler::delete_file_list,
    file::handler::get_file,
    file::handler::get_file_config,
    file::handler::get_file_config_page,
    file::handler::get_file_content,
    file::handler::get_file_page,
    file::handler::get_file_presigned_url,
    file::handler::test_file_config,
    file::handler::update_file_config,
    file::handler::update_file_config_master,
    file::handler::upload_file,
    job::handler::create_job,
    job::handler::delete_job,
    job::handler::delete_job_list,
    job::handler::export_job,
    job::handler::export_job_log,
    job::handler::get_job,
    job::handler::get_job_log,
    job::handler::get_job_log_page,
    job::handler::get_job_next_times,
    job::handler::get_job_page,
    job::handler::sync_job,
    job::handler::trigger_job,
    job::handler::update_job,
    job::handler::update_job_status,
    logger::handler::export_access_log,
    logger::handler::export_error_log,
    logger::handler::get_access_log,
    logger::handler::get_access_log_page,
    logger::handler::get_error_log,
    logger::handler::get_error_log_page,
    logger::handler::update_error_log_status,
    redis::handler::get_redis_monitor_info,
    sse::handler::get_sse_config,
    sse::handler::send_demo_message
))]
pub struct ApiDoc;
