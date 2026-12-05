//! `system_social_client`，对应 Java `SocialClientDO`（`TenantBaseDO`，按租户隔离）。
//! `deleted` 不映射，读写经 `yudao_framework::db`。

use sea_orm::entity::prelude::*;

/// 含客户端密钥，手写 `Debug` 不输出 `client_secret`。
#[derive(Clone, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_social_client")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub name: String,
    pub social_type: i16,
    pub user_type: i16,
    pub client_id: String,
    pub client_secret: String,
    pub agent_id: Option<String>,
    pub public_key: Option<String>,
    pub status: i16,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    pub tenant_id: i64,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SocialClient")
            .field("id", &self.id)
            .field("social_type", &self.social_type)
            .field("user_type", &self.user_type)
            .field("status", &self.status)
            .finish_non_exhaustive()
    }
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
