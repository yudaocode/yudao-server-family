//! `system_user_post`，对应 Java `UserPostDO`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_user_post")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub user_id: i64,
    pub post_id: i64,
    pub creator: Option<String>,
    pub create_time: Option<DateTime>,
    pub updater: Option<String>,
    pub update_time: Option<DateTime>,
    /// 租户编号
    pub tenant_id: i64,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
