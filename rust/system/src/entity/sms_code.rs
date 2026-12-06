//! `system_sms_code`，对应 Java `SmsCodeDO`（`@TenantIgnore`：表有 `tenant_id` 列，默认 0，Java 不读写）。
//! Rust 用 `tenant_id` 绑定签发验证码的租户（见 `sms::code`）。

use sea_orm::entity::prelude::*;

/// 含验证码，手写 `Debug` 不输出 `code`。
#[derive(Clone, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_sms_code")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub mobile: String,
    pub code: String,
    pub create_ip: String,
    pub scene: i16,
    pub today_index: i16,
    /// 0 或 1（Java `IntegerBooleanTypeHandler`）
    pub used: i16,
    pub used_time: Option<DateTime>,
    pub used_ip: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    /// 签发验证码的租户；旧行（Java 写入）为 0
    pub tenant_id: i64,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SmsCode")
            .field("id", &self.id)
            .field("scene", &self.scene)
            .field("used", &self.used)
            .finish_non_exhaustive()
    }
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
