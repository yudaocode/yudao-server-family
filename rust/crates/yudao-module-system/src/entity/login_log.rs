//! `system_login_log`，对应 Java `LoginLogDO`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_login_log")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    /// LoginLogTypeEnum
    pub log_type: i64,
    pub trace_id: String,
    pub user_id: i64,
    pub user_type: i16,
    pub username: String,
    /// LoginResultEnum
    pub result: i16,
    pub user_ip: String,
    pub user_agent: String,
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
