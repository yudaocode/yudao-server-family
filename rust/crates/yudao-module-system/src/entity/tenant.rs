//! `system_tenant`，对应 Java `TenantDO`。其余列随功能需要再映射。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_tenant")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    /// 租户名，Java 注释为唯一，表上没有唯一索引
    pub name: String,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
