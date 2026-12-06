//! `system_notify_message`，对应 Java `NotifyMessageDO`（按租户隔离）。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_notify_message")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub user_id: i64,
    pub user_type: i16,
    pub template_id: i64,
    pub template_code: String,
    pub template_nickname: String,
    pub template_content: String,
    pub template_type: i32,
    /// 模板参数的 JSON 对象
    pub template_params: String,
    pub read_status: bool,
    pub read_time: Option<DateTime>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    pub tenant_id: i64,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
