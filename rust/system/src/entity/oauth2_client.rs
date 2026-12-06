//! `system_oauth2_client`，对应 Java `OAuth2ClientDO（@TenantIgnore）`。`deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_oauth2_client")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub client_id: String,
    pub secret: String,
    pub name: String,
    pub logo: String,
    pub description: Option<String>,
    pub status: i16,
    pub access_token_validity_seconds: i32,
    pub refresh_token_validity_seconds: i32,
    /// JSON 数组文本
    pub redirect_uris: String,
    /// JSON 数组文本
    pub authorized_grant_types: String,
    pub scopes: Option<String>,
    pub auto_approve_scopes: Option<String>,
    pub authorities: Option<String>,
    pub resource_ids: Option<String>,
    pub additional_information: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
