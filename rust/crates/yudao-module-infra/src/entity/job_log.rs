//! `infra_job_log`，对应 Java `JobLogDO`（`@TenantIgnore`，表没有 `tenant_id`）。`deleted` 不映射。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "infra_job_log")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub job_id: i64,
    pub handler_name: String,
    pub handler_param: Option<String>,
    pub execute_index: i16,
    pub begin_time: DateTime,
    pub end_time: Option<DateTime>,
    pub duration: Option<i32>,
    pub status: i16,
    pub result: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
