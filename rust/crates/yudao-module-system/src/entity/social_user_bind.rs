//! `system_social_user_bind`，对应 Java `SocialUserBindDO`（继承 `BaseDO`、没有 `@TenantIgnore`，按租户隔离）。
//! `deleted` 不映射，读写经 `yudao_framework::db`。
//!
//! MySQL 的 `id` 是 `BIGINT UNSIGNED`，查询须经 [`yudao_framework::db::signed_id_select`]。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_social_user_bind")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub user_id: i64,
    pub user_type: i16,
    pub social_type: i16,
    pub social_user_id: i64,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    pub tenant_id: i64,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
