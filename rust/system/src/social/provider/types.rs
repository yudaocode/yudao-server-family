//! 授权相关的类型：平台（`Source`）、JustAuth 的状态码，以及授权失败、令牌与用户。

use serde::Serialize;
use serde_json::Value;

use crate::enums::social_type;

/// JustAuth `AuthResponseStatus` 中用到的项。
pub(super) mod status {
    pub(in crate::social::provider) const FAILURE: i32 = 5000;
    pub(in crate::social::provider) const PARAMETER_INCOMPLETE: (i32, &str) =
        (5002, "Parameter incomplete");
    pub(in crate::social::provider) const UNIDENTIFIED_PLATFORM: (i32, &str) =
        (5005, "Unidentified platform");
    pub(in crate::social::provider) const ILLEGAL_REDIRECT_URI: (i32, &str) =
        (5006, "Illegal redirect uri");
    pub(in crate::social::provider) const ILLEGAL_CODE: (i32, &str) = (5008, "Illegal code");
    pub(in crate::social::provider) const ILLEGAL_STATUS: (i32, &str) = (5009, "Illegal state");
}

/// 社交平台，`name` 为 JustAuth 的 source 名（错误文案的后缀）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Source {
    Gitee,
    DingTalkV2,
    WeChatEnterprise,
    WeChatMp,
    WeChatOpen,
    WeChatMiniProgram,
    Alipay,
    Qq,
    Weibo,
}

impl Source {
    pub(crate) fn of(social_type: i32) -> Option<Self> {
        Some(match social_type {
            social_type::GITEE => Self::Gitee,
            social_type::DINGTALK => Self::DingTalkV2,
            social_type::WECHAT_ENTERPRISE => Self::WeChatEnterprise,
            social_type::WECHAT_MP => Self::WeChatMp,
            social_type::WECHAT_OPEN => Self::WeChatOpen,
            social_type::WECHAT_MINI_PROGRAM => Self::WeChatMiniProgram,
            social_type::ALIPAY_MINI_PROGRAM => Self::Alipay,
            social_type::QQ => Self::Qq,
            social_type::WEIBO => Self::Weibo,
            _ => return None,
        })
    }

    pub(crate) fn name(self) -> &'static str {
        match self {
            Self::Gitee => "GITEE",
            Self::DingTalkV2 => "DINGTALK_V2",
            Self::WeChatEnterprise => "WECHAT_ENTERPRISE",
            Self::WeChatMp => "WECHAT_MP",
            Self::WeChatOpen => "WECHAT_OPEN",
            Self::WeChatMiniProgram => "WECHAT_MINI_PROGRAM",
            Self::Alipay => "ALIPAY",
            Self::Qq => "QQ",
            Self::Weibo => "WEIBO",
        }
    }

    /// yaml `ignore-check-redirect-uri`（小程序另由 Java `AuthRequestFactory` 强制打开）。
    pub(super) fn ignore_check_redirect_uri(self) -> bool {
        matches!(
            self,
            Self::DingTalkV2
                | Self::WeChatEnterprise
                | Self::WeChatMp
                | Self::WeChatMiniProgram
                | Self::Alipay
        )
    }

    /// yaml `ignore-check-state`。
    pub(super) fn ignore_check_state(self) -> bool {
        matches!(self, Self::WeChatMiniProgram | Self::Alipay)
    }
}

/// 授权失败，对应 JustAuth 失败的 `AuthResponse`：`msg` 已带 ` [SOURCE]` 后缀（若 JustAuth 带）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct AuthError {
    pub code: i32,
    pub msg: String,
}

impl AuthError {
    pub(super) fn status((code, msg): (i32, &str), source: Source) -> Self {
        Self {
            code,
            msg: format!("{msg} [{}]", source.name()),
        }
    }

    /// `new AuthException(errorMsg, source)`。
    pub(super) fn failure(msg: &str, source: Source) -> Self {
        Self {
            code: status::FAILURE,
            msg: format!("{msg} [{}]", source.name()),
        }
    }

    /// `new AuthException(errorCode, errorMsg)`：没有后缀。
    pub(super) fn plain(code: i32, msg: String) -> Self {
        Self { code, msg }
    }
}

/// JustAuth `AuthToken`。Jackson 序列化（`raw_token_info`）：字段按声明顺序，`null` 也输出。
/// 含令牌，不派生 `Debug`。
#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct AuthToken {
    pub access_token: Option<String>,
    pub expire_in: i32,
    pub refresh_token: Option<String>,
    pub refresh_token_expire_in: i32,
    pub uid: Option<String>,
    pub open_id: Option<String>,
    pub access_code: Option<String>,
    pub union_id: Option<String>,
    pub scope: Option<String>,
    pub token_type: Option<String>,
    pub id_token: Option<String>,
    pub mac_algorithm: Option<String>,
    pub mac_key: Option<String>,
    pub code: Option<String>,
    pub snapshot_user: bool,
    pub oauth_token: Option<String>,
    pub oauth_token_secret: Option<String>,
    pub user_id: Option<String>,
    pub screen_name: Option<String>,
    pub oauth_callback_confirmed: Option<bool>,
    pub username: Option<String>,
    pub corp_id: Option<String>,
}

/// JustAuth `AuthUser` 中保存到社交用户的项。
pub(crate) struct AuthUser {
    pub uuid: Option<String>,
    pub nickname: Option<String>,
    pub avatar: Option<String>,
    pub token: AuthToken,
    /// `None` 序列化为 `null`（小程序）。
    pub raw_user_info: Option<Value>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_json_keeps_java_field_order_and_nulls() {
        let token = AuthToken {
            access_token: Some("t".into()),
            corp_id: Some("c".into()),
            ..AuthToken::default()
        };
        let json = serde_json::to_string(&token).unwrap();
        assert!(json.starts_with(r#"{"accessToken":"t","expireIn":0,"refreshToken":null,"#));
        assert!(json.contains(r#""snapshotUser":false,"#));
        assert!(json.ends_with(r#""oauthCallbackConfirmed":null,"username":null,"corpId":"c"}"#));
    }
}
