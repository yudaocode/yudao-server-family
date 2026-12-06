//! `system_tenant`，对应 Java `TenantDO（@TenantIgnore）`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_tenant")]
pub struct Model {
    /// 租户编号
    #[sea_orm(primary_key)]
    pub id: i64,
    /// 租户名，Java 注释为唯一，表上没有唯一索引
    pub name: String,
    pub contact_user_id: Option<i64>,
    pub contact_name: String,
    pub contact_mobile: Option<String>,
    /// CommonStatusEnum
    pub status: i16,
    /// 逗号分隔
    pub websites: Option<String>,
    /// 0 为系统套餐
    pub package_id: i64,
    pub expire_time: DateTime,
    pub account_count: i32,
    pub creator: String,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
