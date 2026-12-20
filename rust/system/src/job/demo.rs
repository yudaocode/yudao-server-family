//! 示例定时任务 `demoJob`，对应 Java `DemoJob`。

use std::collections::BTreeMap;

use sea_orm::{
    ColumnTrait, DatabaseConnection, EntityTrait, PaginatorTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::db::not_deleted;
use yudao_framework::job::JobHandler;
use yudao_framework::security::BoxFuture;

use crate::entity::{tenant, user};

/// 示例任务，按租户逐个统计用户数（Java `@TenantJob`）：结果是 `{"租户编号": "用户数量：N"}`。
/// 某个租户失败时记录该租户的错误信息，整体仍算成功（与 Java `TenantJobAspect` 一致）。没有租户时返回空串
/// （Java 返回 null）。Java 并行执行各租户，这里顺序执行。
pub(super) struct DemoJob(pub(super) DatabaseConnection);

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
