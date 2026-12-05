//! `system_dept`，对应 Java `DeptDO`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_dept")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub name: String,
    pub parent_id: i64,
    pub sort: i32,
    pub leader_user_id: Option<i64>,
    pub phone: Option<String>,
    pub email: Option<String>,
    pub status: i16,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    /// 租户编号
    pub tenant_id: i64,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
