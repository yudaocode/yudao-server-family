//! Infra 自带的清理任务：`jobLogCleanJob`、`accessLogCleanJob`、`errorLogCleanJob`。
//! 物理删除 14 天前创建的记录，每批 100 条，忽略租户（Java 标注 `@TenantIgnore`）。

use std::sync::Arc;

use sea_orm::DatabaseConnection;
use yudao_framework::Result;
use yudao_framework::db::delete_batch_by_less_than;
use yudao_framework::job::{JobHandler, JobHandlers};
use yudao_framework::security::BoxFuture;

/// 保留天数，对应 Java `JOB_CLEAN_RETAIN_DAY`。
const RETAIN_DAY: i64 = 14;
/// 每批删除条数，对应 Java `DELETE_LIMIT`。
const DELETE_LIMIT: u64 = 100;

struct LogCleanJob {
    db: DatabaseConnection,
    name: &'static str,
    table: &'static str,
    label: &'static str,
}

impl JobHandler for LogCleanJob {
    fn name(&self) -> &'static str {
        self.name
    }

    fn execute<'a>(&'a self, _param: Option<&'a str>) -> BoxFuture<'a, Result<String>> {
        Box::pin(async move {
            let before =
                yudao_framework::common::util::time::now() - chrono::Duration::days(RETAIN_DAY);
            let count = delete_batch_by_less_than(
                &self.db,
                self.table,
                "create_time",
                before,
                DELETE_LIMIT,
            )
            .await?;
            tracing::info!(
                count,
                "[execute][定时执行清理{}数量 ({}) 个]",
                self.label,
                count
            );
            Ok(format!("定时执行清理{}数量 {} 个", self.label, count))
        })
    }
}

pub(crate) fn handlers(db: &DatabaseConnection) -> JobHandlers {
    [
        ("jobLogCleanJob", "infra_job_log", "定时任务日志"),
        ("accessLogCleanJob", "infra_api_access_log", "访问日志"),
        ("errorLogCleanJob", "infra_api_error_log", "错误日志"),
    ]
    .into_iter()
    .map(|(name, table, label)| {
        Arc::new(LogCleanJob {
            db: db.clone(),
            name,
            table,
            label,
        }) as Arc<dyn JobHandler>
    })
    .collect()
}
