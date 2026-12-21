//! 匿名注册写用户，对应 Java `AdminUserServiceImpl#registerUser`。
//!
//! 注册没有操作日志，审计字段取请求携带的登录用户，匿名时填充列显式写 NULL。

use sea_orm::{ActiveValue, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter};
use yudao_framework::common::enums::common_status;
use yudao_framework::db::not_deleted;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use crate::entity::user;
use crate::enums::error_code::{USER_COUNT_MAX, USER_REGISTER_DISABLED, USER_USERNAME_EXISTS};
use crate::tenant::TenantService;
use crate::user as user_module;

/// Java `AdminUserServiceImpl#USER_REGISTER_ENABLED_KEY`。
pub(super) const USER_REGISTER_ENABLED_KEY: &str = "system.user.register-enabled";

/// 注册开关：参数值必须恰为 `"true"`（区分大小写），参数不存在、为空或其它值都视为关闭。
pub(super) fn is_register_enabled(value: Option<&str>) -> bool {
    value == Some("true")
}

/// Java `registerUser`：校验开关 → 租户账号额度 → 账号唯一，再写入启用状态的用户。`encoded_password` 已按
/// BCrypt 加密。
pub(super) async fn register_user<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    username: &str,
    nickname: &str,
    encoded_password: String,
    operator: Option<String>,
) -> Result<user::Model> {
    // 1.1 校验是否开启注册
    let enabled =
        yudao_module_infra::api::get_config_value_by_key(db, USER_REGISTER_ENABLED_KEY).await?;
    if !is_register_enabled(enabled.as_deref()) {
        return Err(Error::service(USER_REGISTER_DISABLED));
    }
    // 1.2 校验账户配额（Java `handleTenantInfo`：租户存在时才比较）
    if let Some(tenant_id) = tenant.id()
        && let Some(info) = TenantService::get_tenant_in(db, tenant_id).await?
    {
        let count = user::Entity::find()
            .filter(tenant.condition(user::Column::TenantId))
            .filter(not_deleted(user::Entity))
            .count(db)
            .await?;
        if count >= u64::try_from(info.account_count).unwrap_or(0) {
            return Err(Error::service_args(USER_COUNT_MAX, &[&info.account_count]));
        }
    }
    // 1.3 校验账号唯一（Java `validateUserForCreateOrUpdate`，注册只传账号）
    if user_module::repo::select_by_username(db, tenant, username)
        .await?
        .is_some()
    {
        return Err(Error::service(USER_USERNAME_EXISTS));
    }

    // 2. 插入用户
    let now = yudao_framework::common::util::time::now();
    let model = user::ActiveModel {
        username: ActiveValue::Set(username.to_owned()),
        password: ActiveValue::Set(encoded_password),
        nickname: ActiveValue::Set(nickname.to_owned()),
        status: ActiveValue::Set(common_status::ENABLE),
        creator: ActiveValue::Set(operator.clone()),
        updater: ActiveValue::Set(operator),
        create_time: ActiveValue::Set(now),
        update_time: ActiveValue::Set(now),
        tenant_id: ActiveValue::Set(tenant.insert_id()?),
        ..Default::default()
    };
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?)
}

#[cfg(test)]
mod tests {
    use super::is_register_enabled;

    #[test]
    fn switch_requires_exact_true() {
        assert!(is_register_enabled(Some("true")));
        for value in [
            Some("TRUE"),
            Some("True"),
            Some("false"),
            Some(""),
            Some(" true"),
            None,
        ] {
            assert!(!is_register_enabled(value), "{value:?}");
        }
    }
}
