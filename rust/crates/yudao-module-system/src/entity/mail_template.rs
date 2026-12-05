//! `system_mail_template`，对应 Java `MailTemplateDO`（`@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_mail_template")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub name: String,
    pub code: String,
    pub account_id: i64,
    pub nickname: Option<String>,
    pub title: String,
    pub content: String,
    /// 参数名的 JSON 数组
    pub params: String,
    pub status: i16,
    pub remark: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
