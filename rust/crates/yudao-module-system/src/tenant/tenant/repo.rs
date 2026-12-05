//! `system_tenant` 的查询。该表在忽略租户清单里（见 crate 文档），不加租户条件。

use sea_orm::{ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter};
use yudao_framework::Result;
use yudao_framework::db::{not_deleted, select_one};

use crate::entity::tenant::{Column, Entity, Model};

/// Java `TenantMapper#selectByName`：`selectOne(TenantDO::getName, name)`，带逻辑删除条件。
///
/// 名称比较按列的排序规则 `utf8mb4_unicode_ci`，与 Java 在同一个库上的结果一致。
pub(super) async fn select_by_name<C: ConnectionTrait>(
    db: &C,
    name: &str,
) -> Result<Option<Model>> {
    let select = Entity::find()
        .filter(Column::Name.eq(name))
        .filter(not_deleted(Entity));
    select_one(select, db).await
}
