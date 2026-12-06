//! `system_mail_log`，对应 Java `MailLogDO`（`@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_mail_log")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub user_id: Option<i64>,
    pub user_type: Option<i16>,
    /// 逗号拼接（Java `StringListTypeHandler`）
    pub to_mails: String,
    pub cc_mails: Option<String>,
    pub bcc_mails: Option<String>,
    pub account_id: i64,
    pub from_mail: String,
    pub template_id: i64,
    pub template_code: String,
    pub template_nickname: Option<String>,
    pub template_title: String,
    pub template_content: String,
    /// JSON 对象
    pub template_params: String,
    pub send_status: i16,
    pub send_time: Option<DateTime>,
    pub send_message_id: Option<String>,
    pub send_exception: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
