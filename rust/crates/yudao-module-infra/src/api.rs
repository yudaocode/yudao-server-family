//! 供 server 与其它模块调用的入口。system 只经这里调用 infra（rust/AGENTS.md 第 2 节）。

use sea_orm::{ConnectionTrait, DatabaseConnection};
use yudao_framework::Result;
use yudao_framework::apilog::{ApiAccessLog, ApiErrorLog, ApiLogWriter};
use yudao_framework::security::BoxFuture;

use crate::logger::writer;

/// Java `ConfigApi#getConfigValueByKey`：按键读参数配置的值，不校验可见性；不存在为 `None`。
/// `infra_config` 没有租户列。
pub async fn get_config_value_by_key<C: ConnectionTrait>(
    db: &C,
    key: &str,
) -> Result<Option<String>> {
    crate::config::get_config_value_for_api(db, key).await
}

/// API 日志写入，实现 framework 的 [`ApiLogWriter`]，由 server 装到 API 日志中间件。
pub struct DbApiLogWriter(pub DatabaseConnection);

impl ApiLogWriter for DbApiLogWriter {
    fn write_access(&self, log: ApiAccessLog) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move { writer::create_api_access_log(&self.0, log).await })
    }

    fn write_error(&self, log: ApiErrorLog) -> BoxFuture<'_, Result<()>> {
        Box::pin(async move { writer::create_api_error_log(&self.0, log).await })
    }
}
