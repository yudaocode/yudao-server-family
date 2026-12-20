//! 本模块的定时任务处理器：`tokenCleanJob`（Java `TokenCleanJob`）与 `demoJob`（Java `DemoJob`）。

use std::collections::BTreeMap;
use std::sync::Arc;

use sea_orm::{
    ColumnTrait, DatabaseConnection, EntityTrait, PaginatorTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::db::{delete_batch_by_less_than, not_deleted};
use yudao_framework::job::{JobHandler, JobHandlers};
use yudao_framework::security::BoxFuture;

use crate::entity::{tenant, user};

/// 清理过期 14 天的令牌，对应 Java `JOB_CLEAN_RETAIN_DAY`。
const JOB_CLEAN_RETAIN_DAY: i64 = 14;
/// 每批删除条数，对应 Java `DELETE_LIMIT`。
const DELETE_LIMIT: u64 = 100;

/// 物理删除过期超过 14 天的刷新令牌与访问令牌（忽略租户）。Redis 里的访问令牌缓存按自身过期时间淘汰。
struct TokenCleanJob(DatabaseConnection);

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

/// 示例任务，按租户逐个统计用户数（Java `@TenantJob`）：结果是 `{"租户编号": "用户数量：N"}`。
/// 某个租户失败时记录该租户的错误信息，整体仍算成功（与 Java `TenantJobAspect` 一致）。没有租户时返回空串
/// （Java 返回 null）。Java 并行执行各租户，这里顺序执行。
struct DemoJob(DatabaseConnection);

impl DemoJob {
    async fn count_users(&self, tenant_id: i64) -> Result<u64> {
        Ok(user::Entity::find()
            .filter(not_deleted(user::Entity))
            .filter(user::Column::TenantId.eq(tenant_id))
            .count(&self.0)
            .await?)
    }
}

impl JobHandler for DemoJob {
    fn name(&self) -> &'static str {
        "demoJob"
    }

    fn execute<'a>(&'a self, _param: Option<&'a str>) -> BoxFuture<'a, Result<String>> {
        Box::pin(async move {
            let tenants = tenant::Entity::find()
                .filter(not_deleted(tenant::Entity))
                .order_by_asc(tenant::Column::Id)
                .all(&self.0)
                .await?;
            if tenants.is_empty() {
                return Ok(String::new());
            }
            let mut results = BTreeMap::new();
            for tenant in tenants {
                let result = match self.count_users(tenant.id).await {
                    Ok(count) => format!("用户数量：{count}"),
                    Err(error) => {
                        tracing::error!(tenant_id = tenant.id, %error, "[execute][租户执行 Job 发生异常]");
                        error.to_string()
                    }
                };
                results.insert(tenant.id, result);
            }
            serde_json::to_string(&results).map_err(yudao_framework::Error::internal)
        })
    }
}

/// 本模块提供的定时任务处理器，由 server 交给 Infra 的调度器。
pub fn job_handlers(ctx: &crate::Ctx) -> JobHandlers {
    vec![
        Arc::new(TokenCleanJob(ctx.db.clone())),
        Arc::new(DemoJob(ctx.db.clone())),
    ]
}
