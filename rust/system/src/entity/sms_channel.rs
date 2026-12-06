//! `system_sms_channel`，对应 Java `SmsChannelDO`（`@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::entity::prelude::*;

/// 含 API 密钥，手写 `Debug` 不输出 `api_secret`。
#[derive(Clone, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_sms_channel")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub signature: String,
    /// Java `SmsChannelEnum` 的编码
    pub code: String,
    pub status: i16,
    pub remark: Option<String>,
    pub api_key: String,
    pub api_secret: Option<String>,
    pub callback_url: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SmsChannel")
            .field("id", &self.id)
            .field("signature", &self.signature)
            .field("code", &self.code)
            .field("status", &self.status)
            .finish_non_exhaustive()
    }
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
