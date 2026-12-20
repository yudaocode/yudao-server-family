//! API 日志的落库实现。

use sea_orm::DatabaseConnection;
use yudao_framework::Result;
use yudao_framework::apilog::{ApiAccessLog, ApiErrorLog, ApiLogWriter};
use yudao_framework::security::BoxFuture;

use crate::logger::writer;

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
