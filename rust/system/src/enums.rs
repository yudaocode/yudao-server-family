//! 本模块用到的通用枚举取值，对应 Java `CommonStatusEnum` 等。

/// Java `CommonStatusEnum`。
pub(crate) mod common_status {
    pub(crate) const ENABLE: i16 = 0;
    pub(crate) const DISABLE: i16 = 1;
}

/// Java `DictTypeConstants`（system 与 framework 通用部分），Excel 字典列用。
pub(crate) mod dict_types {
    pub(crate) const COMMON_STATUS: &str = "common_status";
    pub(crate) const USER_SEX: &str = "system_user_sex";
    pub(crate) const DATA_SCOPE: &str = "system_data_scope";
    pub(crate) const LOGIN_TYPE: &str = "system_login_type";
    pub(crate) const LOGIN_RESULT: &str = "system_login_result";
}

/// Java `MenuTypeEnum` 与 `MenuDO.ID_ROOT`。
pub(crate) mod menu_type {
    pub(crate) const DIR: i16 = 1;
    pub(crate) const MENU: i16 = 2;
    pub(crate) const BUTTON: i16 = 3;
    pub(crate) const ID_ROOT: i64 = 0;
}

/// Java `RoleCodeEnum`。
pub(crate) mod role_code {
    pub(crate) const SUPER_ADMIN: &str = "super_admin";
    pub(crate) const TENANT_ADMIN: &str = "tenant_admin";
}

/// Java `DataScopeEnum`。
pub(crate) mod data_scope {
    pub(crate) const ALL: i16 = 1;
    pub(crate) const DEPT_CUSTOM: i16 = 2;
    pub(crate) const DEPT_ONLY: i16 = 3;
    pub(crate) const DEPT_AND_CHILD: i16 = 4;
    pub(crate) const SELF: i16 = 5;
}

/// Java `RoleTypeEnum`。
pub(crate) mod role_type {
    pub(crate) const SYSTEM: i16 = 1;
    pub(crate) const CUSTOM: i16 = 2;
}

/// Java `LoginLogTypeEnum`。
pub(crate) mod login_log_type {
    pub(crate) const LOGIN_USERNAME: i64 = 100;
    pub(crate) const LOGIN_SOCIAL: i64 = 101;
    pub(crate) const LOGIN_MOBILE: i64 = 103;
    pub(crate) const LOGOUT_SELF: i64 = 200;
    /// 管理员在「令牌管理」里强制退出。
    pub(crate) const LOGOUT_DELETE: i64 = 202;
}

/// Java `LoginResultEnum`。
pub(crate) mod login_result {
    pub(crate) const SUCCESS: i16 = 0;
    pub(crate) const BAD_CREDENTIALS: i16 = 10;
    pub(crate) const USER_DISABLED: i16 = 20;
    pub(crate) const CAPTCHA_CODE_ERROR: i16 = 31;
}
