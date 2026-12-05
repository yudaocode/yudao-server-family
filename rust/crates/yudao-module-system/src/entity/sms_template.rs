//! `system_sms_template`，对应 Java `SmsTemplateDO`（`@TenantIgnore`，表没有 `tenant_id`）。

use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_sms_template")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    /// Java `SmsTemplateTypeEnum`
    pub r#type: i16,
    pub status: i16,
    pub code: String,
    pub name: String,
    pub content: String,
    /// JSON 数组（Java `JacksonTypeHandler`）
    pub params: String,
    pub remark: Option<String>,
    pub api_template_id: String,
    pub channel_id: i64,
    /// 冗余的渠道编码
    pub channel_code: String,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
