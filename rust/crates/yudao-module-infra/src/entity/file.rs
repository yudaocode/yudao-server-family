//! `infra_file`，对应 Java `FileDO（`@TenantIgnore`）`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "infra_file")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub config_id: Option<i64>,
    pub name: Option<String>,
    pub path: String,
    pub url: String,
    pub r#type: Option<String>,
    pub size: i32,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
