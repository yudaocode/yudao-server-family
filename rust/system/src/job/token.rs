//! 清理过期令牌的定时任务 `tokenCleanJob`，对应 Java `TokenCleanJob`。

use sea_orm::DatabaseConnection;
use yudao_framework::Result;
use yudao_framework::db::delete_batch_by_less_than;
use yudao_framework::job::JobHandler;
use yudao_framework::security::BoxFuture;

/// 清理过期 14 天的令牌，对应 Java `JOB_CLEAN_RETAIN_DAY`。
const JOB_CLEAN_RETAIN_DAY: i64 = 14;
/// 每批删除条数，对应 Java `DELETE_LIMIT`。
const DELETE_LIMIT: u64 = 100;

/// 物理删除过期超过 14 天的刷新令牌与访问令牌（忽略租户）。Redis 里的访问令牌缓存按自身过期时间淘汰。
pub(super) struct TokenCleanJob(pub(super) DatabaseConnection);

impl JobHandler for TokenCleanJob {
    fn name(&self) -> &'static str {
        "tokenCleanJob"
    }

    fn execute<'a>(&'a self, _param: Option<&'a str>) -> BoxFuture<'a, Result<String>> {
        Box::pin(async move {
            let before = yudao_framework::common::util::time::now()
                - chrono::Duration::days(JOB_CLEAN_RETAIN_DAY);
            let refresh_count = delete_batch_by_less_than(
                &self.0,
                "system_oauth2_refresh_token",
                "expires_time",
                before,
                DELETE_LIMIT,
            )
            .await?;
            tracing::info!("[execute][定时执行清理刷新令牌数量 ({}) 个]", refresh_count);
            let access_count = delete_batch_by_less_than(
                &self.0,
                "system_oauth2_access_token",
                "expires_time",
                before,
                DELETE_LIMIT,
            )
            .await?;
            tracing::info!("[execute][定时执行清理访问令牌数量 ({}) 个]", access_count);
            Ok(format!(
                "定时执行清理刷新令牌数量 {refresh_count} 个，访问令牌数量 {access_count} 个"
            ))
        })
    }
}
