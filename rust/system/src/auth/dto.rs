use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{
    Violations, in_enum, length, mobile, not_blank, not_empty, pattern,
};

use crate::entity::{menu, oauth2_access_token, user};
use crate::enums::sms_scene;
use crate::social::dto::{AUTH_CODE_TOO_LONG, AUTH_STATE_TOO_LONG, within_auth_param_len};

/// Java `SocialTypeEnum` 的取值。
const SOCIAL_TYPES: [i32; 9] = [10, 20, 30, 31, 32, 34, 40, 50, 60];

static USERNAME_PATTERN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-zA-Z0-9]{4,30}$").expect("合法的正则"));

/// 二维码编号与领取凭证：`[a-f0-9]{32}`。
static QRCODE_HEX_PATTERN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-f0-9]{32}$").expect("合法的正则"));

/// Java `AuthLoginReqVO`。未知字段忽略（前端会多带 `tenantName`、`rememberMe`）。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthLoginReqVo {
    #[schema(required = true, min_length = 4, max_length = 30)]
    pub username: Option<String>,
    #[schema(required = true, format = Password, write_only, min_length = 4, max_length = 16)]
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
    #[schema(required = true)]
    pub r#type: Option<i32>,
    #[schema(required = true)]
    pub code: Option<String>,
    #[schema(required = true)]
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
    #[schema(required = true)]
    pub mobile: Option<String>,
    #[schema(required = true)]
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
    #[schema(required = true)]
    pub mobile: Option<String>,
    #[schema(required = true)]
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
    #[schema(required = true)]
    pub password: Option<String>,
    #[schema(required = true)]
    pub mobile: Option<String>,
    #[schema(required = true)]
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

/// Java `AuthRegisterReqVO`（继承 `CaptchaVerificationReqVO`：验证码开启时由 service 校验）。含密码，不派生
/// `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthRegisterReqVo {
    pub captcha_verification: Option<String>,
    #[schema(required = true)]
    pub username: Option<String>,
    #[schema(required = true)]
    pub nickname: Option<String>,
    #[schema(required = true)]
    pub password: Option<String>,
}

impl Validate for AuthRegisterReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let username = self.username.as_deref();
        let nickname = self.nickname.as_deref();
        let password = self.password.as_deref();
        let mut violations = Violations::new();
        violations
            .check("username", not_blank(username), "用户账号不能为空")
            .check(
                "username",
                length(username, 4, 30),
                "用户账号长度为 4-30 个字符",
            )
            .check(
                "username",
                pattern(username, &USERNAME_PATTERN),
                "用户账号由 数字、字母 组成",
            )
            .check("nickname", not_blank(nickname), "用户昵称不能为空")
            .check(
                "nickname",
                length(nickname, 0, 30),
                "用户昵称长度不能超过 30 个字符",
            )
            .check("password", not_empty(password), "密码不能为空")
            .check("password", length(password, 4, 16), "密码长度为 4-16 位");
        violations.finish()
    }
}

/// Java `AuthQrcodeConfirmReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthQrcodeConfirmReqVo {
    pub qrcode_id: Option<String>,
}

impl Validate for AuthQrcodeConfirmReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut violations = Violations::new();
        check_qrcode_id(&mut violations, self.qrcode_id.as_deref());
        violations.finish()
    }
}

/// Java `AuthQrcodePollReqVO`（继承 `AuthQrcodeConfirmReqVO`）。含领取凭证，不派生 `Debug`。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthQrcodePollReqVo {
    pub qrcode_id: Option<String>,
    #[schema(required = true)]
    pub secret: Option<String>,
}

impl Validate for AuthQrcodePollReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let secret = self.secret.as_deref();
        let mut violations = Violations::new();
        check_qrcode_id(&mut violations, self.qrcode_id.as_deref());
        violations
            .check("secret", not_empty(secret), "领取凭证不能为空")
            .check(
                "secret",
                pattern(secret, &QRCODE_HEX_PATTERN),
                "领取凭证格式不正确",
            );
        violations.finish()
    }
}

/// `@NotEmpty`、`@Pattern(regexp = "[a-f0-9]{32}")` 的二维码编号校验。
fn check_qrcode_id(violations: &mut Violations, qrcode_id: Option<&str>) {
    violations
        .check("qrcodeId", not_empty(qrcode_id), "二维码编号不能为空")
        .check(
            "qrcodeId",
            pattern(qrcode_id, &QRCODE_HEX_PATTERN),
            "二维码编号格式不正确",
        );
}

/// Java `AuthQrcodeCreateRespVO`。含领取凭证，不派生 `Debug`。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthQrcodeCreateRespVo {
    pub qrcode_id: String,
    pub secret: String,
    pub qr_content: String,
    pub expires_in: i32,
}

/// Java `AuthQrcodePollRespVO`：`login` 只在已确认并领取时返回，否则为 `null`。含令牌，不派生 `Debug`。
#[derive(Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct AuthQrcodePollRespVo {
    pub status: i32,
    pub login: Option<AuthLoginRespVo>,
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

#[cfg(test)]
mod tests {
    use validator::{Validate, ValidationErrors, ValidationErrorsKind};

    use super::{AuthLoginReqVo, AuthQrcodeConfirmReqVo, AuthQrcodePollReqVo, AuthRegisterReqVo};

    /// 与 `ValidatedJson` 一致：按字段名排序后取首个字段的首条文案。
    fn first_message(result: Result<(), ValidationErrors>) -> Option<String> {
        let errors = result.err()?;
        let mut fields: Vec<_> = errors.errors().iter().collect();
        fields.sort_by(|left, right| left.0.cmp(right.0));
        fields.into_iter().find_map(|(_, kind)| match kind {
            ValidationErrorsKind::Field(list) => list
                .first()
                .and_then(|error| error.message.as_ref().map(ToString::to_string)),
            _ => None,
        })
    }

    fn register(
        username: Option<&str>,
        nickname: Option<&str>,
        password: Option<&str>,
    ) -> Option<String> {
        first_message(
            AuthRegisterReqVo {
                captcha_verification: None,
                username: username.map(ToOwned::to_owned),
                nickname: nickname.map(ToOwned::to_owned),
                password: password.map(ToOwned::to_owned),
            }
            .validate(),
        )
    }

    /// 文案与取舍顺序对应 `AuthRegisterReqVO`（`@NotBlank`、`@Size`、`@Pattern`、`@Length`）。
    #[test]
    fn register_validation_messages() {
        assert_eq!(register(Some("abcd"), Some("n"), Some("pass1234")), None);
        let cases = [
            (None, Some("n"), Some("pass1234"), "用户账号不能为空"),
            (Some("  "), Some("n"), Some("pass1234"), "用户账号不能为空"),
            (
                Some("ab"),
                Some("n"),
                Some("pass1234"),
                "用户账号长度为 4-30 个字符",
            ),
            (
                Some("ab_cd"),
                Some("n"),
                Some("pass1234"),
                "用户账号由 数字、字母 组成",
            ),
            (
                Some("abcd"),
                Some(" "),
                Some("pass1234"),
                "用户昵称不能为空",
            ),
            (Some("abcd"), None, Some("pass1234"), "用户昵称不能为空"),
            (
                Some("abcd"),
                Some(&"n".repeat(31)),
                Some("pass1234"),
                "用户昵称长度不能超过 30 个字符",
            ),
            (Some("abcd"), Some("n"), None, "密码不能为空"),
            (Some("abcd"), Some("n"), Some(""), "密码不能为空"),
            (Some("abcd"), Some("n"), Some("123"), "密码长度为 4-16 位"),
            (
                Some("abcd"),
                Some("n"),
                Some(&"1".repeat(17)),
                "密码长度为 4-16 位",
            ),
        ];
        for (username, nickname, password, message) in cases {
            assert_eq!(
                register(username, nickname, password).as_deref(),
                Some(message),
                "{username:?} {nickname:?} {password:?}"
            );
        }
    }

    /// 文案对应 `AuthLoginReqVO`；社交参数只在带 `socialType` 时必填，长度上限是 Rust 额外加的（见 DIFF.md）。
    #[test]
    fn login_validation_messages() {
        let long = "c".repeat(257);
        for (changes, message) in [
            (serde_json::json!({}), None),
            (
                serde_json::json!({"username": null}),
                Some("登录账号不能为空"),
            ),
            (
                serde_json::json!({"username": ""}),
                Some("登录账号不能为空"),
            ),
            (
                serde_json::json!({"username": "abc"}),
                Some("账号长度为 4-30 位"),
            ),
            (serde_json::json!({"username": "a".repeat(30)}), None),
            (
                serde_json::json!({"username": "a".repeat(31)}),
                Some("账号长度为 4-30 位"),
            ),
            (
                serde_json::json!({"username": "ab_cd"}),
                Some("账号格式为数字以及字母"),
            ),
            (serde_json::json!({"password": null}), Some("密码不能为空")),
            (
                serde_json::json!({"password": "123"}),
                Some("密码长度为 4-16 位"),
            ),
            (
                serde_json::json!({"password": "1".repeat(17)}),
                Some("密码长度为 4-16 位"),
            ),
            (
                serde_json::json!({"socialType": 20}),
                Some("授权码不能为空"),
            ),
            (
                serde_json::json!({"socialType": 20, "socialCode": "c"}),
                Some("授权 state 不能为空"),
            ),
            (
                serde_json::json!({"socialType": 20, "socialCode": "c", "socialState": "s"}),
                None,
            ),
            (
                serde_json::json!({"socialCode": long}),
                Some(super::AUTH_CODE_TOO_LONG),
            ),
        ] {
            let mut body = serde_json::json!({"username": "abcd", "password": "pass1234"});
            let fields = body.as_object_mut().unwrap();
            fields.extend(changes.as_object().unwrap().clone());
            let req: AuthLoginReqVo = serde_json::from_value(body).unwrap();
            assert_eq!(
                first_message(req.validate()).as_deref(),
                message,
                "{changes}"
            );
        }
    }

    fn confirm(qrcode_id: Option<&str>) -> Option<String> {
        first_message(
            AuthQrcodeConfirmReqVo {
                qrcode_id: qrcode_id.map(ToOwned::to_owned),
            }
            .validate(),
        )
    }

    fn poll(qrcode_id: Option<&str>, secret: Option<&str>) -> Option<String> {
        first_message(
            AuthQrcodePollReqVo {
                qrcode_id: qrcode_id.map(ToOwned::to_owned),
                secret: secret.map(ToOwned::to_owned),
            }
            .validate(),
        )
    }

    /// `[a-f0-9]{32}`：长度、大小写与字符集都按整串匹配。
    #[test]
    fn qrcode_validation_messages() {
        let good = "a".repeat(32);
        assert_eq!(confirm(Some(&good)), None);
        assert_eq!(confirm(None).as_deref(), Some("二维码编号不能为空"));
        assert_eq!(confirm(Some("")).as_deref(), Some("二维码编号不能为空"));
        for bad in [
            "A".repeat(32),
            "a".repeat(31),
            "a".repeat(33),
            "g".repeat(32),
        ] {
            assert_eq!(
                confirm(Some(&bad)).as_deref(),
                Some("二维码编号格式不正确"),
                "{bad}"
            );
        }
        assert_eq!(poll(Some(&good), Some(&good)), None);
        assert_eq!(
            poll(None, Some(&good)).as_deref(),
            Some("二维码编号不能为空")
        );
        assert_eq!(poll(Some(&good), None).as_deref(), Some("领取凭证不能为空"));
        assert_eq!(
            poll(Some(&good), Some(&format!("{good}0"))).as_deref(),
            Some("领取凭证格式不正确")
        );
        // 字段按名称排序：二维码编号先于领取凭证
        assert_eq!(
            poll(Some("x"), Some("y")).as_deref(),
            Some("二维码编号格式不正确")
        );
    }
}
