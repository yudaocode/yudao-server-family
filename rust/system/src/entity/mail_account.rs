//! `system_mail_account`，对应 Java `MailAccountDO`（`@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::entity::prelude::*;

/// 含 SMTP 密码，不派生 `Debug`。
#[derive(Clone, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_mail_account")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub mail: String,
    pub username: String,
    pub password: String,
    pub host: String,
    pub port: i32,
    pub ssl_enable: bool,
    pub starttls_enable: bool,
    /// SMTP 读超时（毫秒），0 表示不限制
    pub timeout: i32,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("MailAccount")
            .field("id", &self.id)
            .field("mail", &self.mail)
            .field("host", &self.host)
            .field("port", &self.port)
            .finish_non_exhaustive()
    }
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
