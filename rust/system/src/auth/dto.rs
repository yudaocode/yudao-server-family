use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{
    Violations, in_enum, length, mobile, not_empty, pattern,
};

use crate::entity::{menu, oauth2_access_token, user};
use crate::enums::sms_scene;
use crate::social::dto::{AUTH_CODE_TOO_LONG, AUTH_STATE_TOO_LONG, within_auth_param_len};

/// Java `SocialTypeEnum` 的取值。
const SOCIAL_TYPES: [i32; 9] = [10, 20, 30, 31, 32, 34, 40, 50, 60];

static USERNAME_PATTERN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-zA-Z0-9]{4,30}$").expect("合法的正则"));

/// Java `AuthLoginReqVO`。未知字段忽略（前端会多带 `tenantName`、`rememberMe`）。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthLoginReqVo {
    pub username: Option<String>,
    pub password: Option<String>,
    /// 验证码开启时由 service 校验（Java `CodeEnableGroup`）
    pub captcha_verification: Option<String>,
    pub social_type: Option<i32>,
    pub social_code: Option<String>,
    pub social_state: Option<String>,
}

impl Validate for AuthLoginReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let username = self.username.as_deref();
        let password = self.password.as_deref();
        let mut violations = Violations::new();
        violations
            .check("username", not_empty(username), "登录账号不能为空")
            .check("username", length(username, 4, 30), "账号长度为 4-30 位")
            .check(
                "username",
                pattern(username, &USERNAME_PATTERN),
                "账号格式为数字以及字母",
            )
            .check("password", not_empty(password), "密码不能为空")
            .check("password", length(password, 4, 16), "密码长度为 4-16 位");
        if let Err(message) = in_enum(self.social_type, &SOCIAL_TYPES) {
            violations.check("socialType", false, message);
        }
        violations
            .check(
                "socialCodeValid",
                self.social_type.is_none() || not_empty(self.social_code.as_deref()),
                "授权码不能为空",
            )
            .check(
                "socialState",
                self.social_type.is_none() || not_empty(self.social_state.as_deref()),
                "授权 state 不能为空",
            )
            .check(
                "socialCode",
                within_auth_param_len(self.social_code.as_deref()),
                AUTH_CODE_TOO_LONG,
            )
            .check(
                "socialState",
                within_auth_param_len(self.social_state.as_deref()),
                AUTH_STATE_TOO_LONG,
            );
        violations.finish()
    }
}

/// Java `AuthSocialLoginReqVO`。含授权码，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthSocialLoginReqVo {
    pub r#type: Option<i32>,
    pub code: Option<String>,
    pub state: Option<String>,
}

impl Validate for AuthSocialLoginReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut violations = Violations::new();
        if let Err(message) = in_enum(self.r#type, &SOCIAL_TYPES) {
            violations.check("type", false, message);
        }
        violations
            .check("type", self.r#type.is_some(), "社交平台的类型不能为空")
            .check("code", not_empty(self.code.as_deref()), "授权码不能为空")
            .check("state", not_empty(self.state.as_deref()), "state 不能为空")
            .check(
                "code",
                within_auth_param_len(self.code.as_deref()),
                AUTH_CODE_TOO_LONG,
            )
            .check(
                "state",
                within_auth_param_len(self.state.as_deref()),
                AUTH_STATE_TOO_LONG,
            );
        violations.finish()
    }
}

/// Java `AuthSmsSendReqVO`（继承 `CaptchaVerificationReqVO`：重置密码场景且验证码开启时由 service 校验）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthSmsSendReqVo {
    pub mobile: Option<String>,
    pub scene: Option<i32>,
    pub captcha_verification: Option<String>,
}

impl Validate for AuthSmsSendReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mobile_value = self.mobile.as_deref();
        let mut violations = Violations::new();
        violations
            .check("mobile", not_empty(mobile_value), "手机号不能为空")
            .check("mobile", mobile(mobile_value), "手机号格式不正确")
            .check("scene", self.scene.is_some(), "发送场景不能为空");
        if let Err(message) = in_enum(self.scene, &sms_scene::ALL) {
            violations.check("scene", false, message);
        }
        violations.finish()
    }
}

/// Java `AuthSmsLoginReqVO`。含验证码，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthSmsLoginReqVo {
    pub mobile: Option<String>,
    pub code: Option<String>,
}

impl Validate for AuthSmsLoginReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mobile_value = self.mobile.as_deref();
        let mut violations = Violations::new();
        violations
            .check("mobile", not_empty(mobile_value), "手机号不能为空")
            .check("mobile", mobile(mobile_value), "手机号格式不正确")
            .check("code", not_empty(self.code.as_deref()), "验证码不能为空");
        violations.finish()
    }
}

/// Java `AuthResetPasswordReqVO`。含密码与验证码，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthResetPasswordReqVo {
    pub password: Option<String>,
    pub mobile: Option<String>,
    pub code: Option<String>,
}

impl Validate for AuthResetPasswordReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let password = self.password.as_deref();
        let mobile_value = self.mobile.as_deref();
        let mut violations = Violations::new();
        violations
            .check("password", not_empty(password), "密码不能为空")
            .check("password", length(password, 4, 16), "密码长度为 4-16 位")
            .check("mobile", not_empty(mobile_value), "手机号不能为空")
            .check("mobile", mobile(mobile_value), "手机号格式不正确")
            .check(
                "code",
                not_empty(self.code.as_deref()),
                "手机手机短信验证码不能为空",
            );
        violations.finish()
    }
}

/// Java `AuthLoginRespVO`。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthLoginRespVo {
    #[schema(value_type = i64)]
    pub user_id: JsonLong,
    pub access_token: String,
    pub refresh_token: String,
    #[schema(value_type = i64)]
    pub expires_time: JsonDateTime,
}

impl From<oauth2_access_token::Model> for AuthLoginRespVo {
    fn from(token: oauth2_access_token::Model) -> Self {
        Self {
            user_id: JsonLong(token.user_id),
            access_token: token.access_token,
            refresh_token: token.refresh_token,
            expires_time: JsonDateTime(token.expires_time),
        }
    }
}

/// Java `AuthPermissionInfoRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthPermissionInfoRespVo {
    pub user: UserVo,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
    pub menus: Vec<MenuVo>,
}

#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct UserVo {
    #[schema(value_type = i64)]
    pub id: JsonLong,
    pub nickname: String,
    pub avatar: Option<String>,
    #[schema(value_type = Option<i64>)]
    pub dept_id: Option<JsonLong>,
    pub username: String,
    pub email: Option<String>,
}

impl From<&user::Model> for UserVo {
    fn from(user: &user::Model) -> Self {
        Self {
            id: JsonLong(user.id),
            nickname: user.nickname.clone(),
            avatar: user.avatar.clone(),
            dept_id: user.dept_id.map(JsonLong),
            username: user.username.clone(),
            email: user.email.clone(),
        }
    }
}

/// Java `AuthPermissionInfoRespVO.MenuVO`。没有子节点时 `children` 为 `null`（前端依赖）。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct MenuVo {
    #[schema(value_type = i64)]
    pub id: JsonLong,
    #[schema(value_type = i64)]
    pub parent_id: JsonLong,
    pub name: String,
    pub path: Option<String>,
    pub component: Option<String>,
    pub component_name: Option<String>,
    pub icon: Option<String>,
    pub visible: bool,
    pub keep_alive: bool,
    pub always_show: bool,
    #[schema(no_recursion)]
    pub children: Option<Vec<MenuVo>>,
}

impl From<&menu::Model> for MenuVo {
    fn from(menu: &menu::Model) -> Self {
        Self {
            id: JsonLong(menu.id),
            parent_id: JsonLong(menu.parent_id),
            name: menu.name.clone(),
            path: menu.path.clone(),
            component: menu.component.clone(),
            component_name: menu.component_name.clone(),
            icon: menu.icon.clone(),
            visible: menu.visible,
            keep_alive: menu.keep_alive,
            always_show: menu.always_show,
            children: None,
        }
    }
}
