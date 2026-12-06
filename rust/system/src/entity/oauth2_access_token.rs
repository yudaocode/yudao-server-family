//! `system_oauth2_access_token`，对应 Java `OAuth2AccessTokenDO`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_oauth2_access_token")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub user_id: i64,
    pub user_type: i16,
    /// JSON
    pub user_info: String,
    pub access_token: String,
    pub refresh_token: String,
    pub client_id: String,
    /// JSON 数组文本
    pub scopes: Option<String>,
    pub expires_time: DateTime,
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
