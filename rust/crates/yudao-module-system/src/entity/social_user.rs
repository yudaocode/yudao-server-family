//! `system_social_user`，对应 Java `SocialUserDO`（继承 `BaseDO`、没有 `@TenantIgnore`：Java 租户拦截器照样按
//! `tenant_id` 过滤并在插入时写入，这里同样按租户隔离）。`deleted` 不映射，读写经 `yudao_framework::db`。
//!
//! MySQL 的 `id` 是 `BIGINT UNSIGNED`，查询须经 [`yudao_framework::db::signed_id_select`]。

use sea_orm::entity::prelude::*;

/// 含社交平台令牌与授权码，手写 `Debug` 只输出编号与类型。
#[derive(Clone, PartialEq, Eq, DeriveEntityModel)]
#[sea_orm(table_name = "system_social_user")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i64,
    pub r#type: i16,
    pub openid: String,
    pub token: Option<String>,
    pub raw_token_info: String,
    pub nickname: String,
    pub avatar: Option<String>,
    pub raw_user_info: String,
    pub code: String,
    pub state: Option<String>,
    pub creator: Option<String>,
    pub create_time: DateTime,
    pub updater: Option<String>,
    pub update_time: DateTime,
    pub tenant_id: i64,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SocialUser")
            .field("id", &self.id)
            .field("type", &self.r#type)
            .finish_non_exhaustive()
    }
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {}

impl ActiveModelBehavior for ActiveModel {}
