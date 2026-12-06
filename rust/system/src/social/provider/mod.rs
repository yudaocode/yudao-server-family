//! 社交平台授权，对应 JustAuth 1.16 的 `AuthRequest` 各平台实现与 Redis 版 `AuthStateCache`。
//!
//! - 支持钉钉（新版 `DINGTALK_V2`）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、
//!   QQ、微博的授权地址生成（这四个平台没有 yaml 的 `ignore-check-redirect-uri`，登录、绑定时回调地址为空，
//!   与 Java 一样在构造请求时报 `Illegal redirect uri`）。支付宝小程序（`ALIPAY`）不支持，由 service 拒绝。
//! - 各平台的 `ignore-check-redirect-uri`、`ignore-check-state` 取 Java `application-*.yaml` 的
//!   `justauth.type.*`；凭据只来自 `system_social_client`，不内置 yaml 里的示例密钥。
//! - 授权 `state` 写入 Redis `social_auth_state:{state}`，24 小时过期（yaml `justauth.cache`），值为租户、用户类型、
//!   平台与社交客户端。登录、绑定时值与本次请求一致才原子删除（Lua 比较并删除），一个 state 只能用一次；
//!   上下文不符的请求不通过，也不消耗它（`RedisStateCache` 的值为 state 本身，只检查存在、不删除）。
//! - 服务端请求的查询参数都做 URL 编码（JustAuth 原样拼接）；授权地址中的 `client_id`、`agentid` 编码，
//!   回调地址按 JustAuth 原样（公众号编码），以免改变前端传入的地址。
//! - 平台返回的错误只给本地文案与平台错误码（[`http::platform_error`]），平台的 `message`/`errmsg` 原文（微信、
//!   企业微信会附带 hint、调用方 IP、rid）不进入返回、审计与运行日志（JustAuth 回显平台文案，钉钉换取令牌失败时
//!   回显整个响应）。网络错误与非 JSON 响应给本地文案，详情（去掉请求地址）写运行日志。
//!
//! 文件：`http`（协议客户端与取值助手）、`state`（授权 state 缓存），以及各平台的授权码登录 `dingtalk`、
//! `wecom`、`wechat_mp`、`wechat_mini_program`；授权地址与登录流程在本文件。

use serde::Serialize;
use serde_json::Value;
use yudao_framework::redis::RedisConnection;

mod dingtalk;
mod http;
mod state;
mod wechat_mini_program;
mod wechat_mp;
mod wecom;

pub(crate) use http::SocialHttp;
use http::{build_url, encode};

/// Java `SocialTypeEnum`。
pub(crate) mod social_type {
    pub(crate) const GITEE: i32 = 10;
    pub(crate) const DINGTALK: i32 = 20;
    pub(crate) const WECHAT_ENTERPRISE: i32 = 30;
    pub(crate) const WECHAT_MP: i32 = 31;
    pub(crate) const WECHAT_OPEN: i32 = 32;
    pub(crate) const WECHAT_MINI_PROGRAM: i32 = 34;
    pub(crate) const ALIPAY_MINI_PROGRAM: i32 = 40;
    pub(crate) const QQ: i32 = 50;
    pub(crate) const WEIBO: i32 = 60;

    pub(crate) const ALL: [i32; 9] = [
        GITEE,
        DINGTALK,
        WECHAT_ENTERPRISE,
        WECHAT_MP,
        WECHAT_OPEN,
        WECHAT_MINI_PROGRAM,
        ALIPAY_MINI_PROGRAM,
        QQ,
        WEIBO,
    ];
}

/// JustAuth `AuthResponseStatus` 中用到的项。
mod status {
    pub(super) const FAILURE: i32 = 5000;
    pub(super) const PARAMETER_INCOMPLETE: (i32, &str) = (5002, "Parameter incomplete");
    pub(super) const UNIDENTIFIED_PLATFORM: (i32, &str) = (5005, "Unidentified platform");
    pub(super) const ILLEGAL_REDIRECT_URI: (i32, &str) = (5006, "Illegal redirect uri");
    pub(super) const ILLEGAL_CODE: (i32, &str) = (5008, "Illegal code");
    pub(super) const ILLEGAL_STATUS: (i32, &str) = (5009, "Illegal state");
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
    fn ignore_check_redirect_uri(self) -> bool {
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
    fn ignore_check_state(self) -> bool {
        matches!(self, Self::WeChatMiniProgram | Self::Alipay)
    }
}

/// 合并后的授权配置（JustAuth `AuthConfig` 中用到的项）。含密钥，不派生 `Debug`。
pub(crate) struct AuthConfig {
    pub client_id: String,
    pub client_secret: String,
    pub agent_id: Option<String>,
    pub redirect_uri: Option<String>,
}

/// 授权失败，对应 JustAuth 失败的 `AuthResponse`：`msg` 已带 ` [SOURCE]` 后缀（若 JustAuth 带）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct AuthError {
    pub code: i32,
    pub msg: String,
}

impl AuthError {
    fn status((code, msg): (i32, &str), source: Source) -> Self {
        Self {
            code,
            msg: format!("{msg} [{}]", source.name()),
        }
    }

    /// `new AuthException(errorMsg, source)`。
    fn failure(msg: &str, source: Source) -> Self {
        Self {
            code: status::FAILURE,
            msg: format!("{msg} [{}]", source.name()),
        }
    }

    /// `new AuthException(errorCode, errorMsg)`：没有后缀。
    fn plain(code: i32, msg: String) -> Self {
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

// ========== 授权请求 ==========

/// 一次授权请求，对应 JustAuth `AuthDefaultRequest` 的各平台实现。
pub(crate) struct AuthRequest<'a> {
    http: &'a SocialHttp,
    source: Source,
    config: AuthConfig,
}

impl<'a> AuthRequest<'a> {
    /// JustAuth 构造器：`AuthChecker.isSupportedAuth` 与 `checkConfig`。
    pub(crate) fn new(
        http: &'a SocialHttp,
        source: Source,
        config: AuthConfig,
    ) -> Result<Self, AuthError> {
        let mut supported = !config.client_id.is_empty() && !config.client_secret.is_empty();
        if supported && source == Source::WeChatEnterprise {
            supported = config.agent_id.as_deref().is_some_and(|id| !id.is_empty());
        }
        if !supported {
            return Err(AuthError::status(status::PARAMETER_INCOMPLETE, source));
        }
        if !source.ignore_check_redirect_uri() {
            let redirect_uri = config.redirect_uri.as_deref().unwrap_or_default();
            let http_like = ["http://", "https://", "http%3A%2F%2F", "https%3A%2F%2F"]
                .iter()
                .any(|prefix| redirect_uri.starts_with(prefix));
            if !http_like {
                return Err(AuthError::status(status::ILLEGAL_REDIRECT_URI, source));
            }
        }
        Ok(Self {
            http,
            source,
            config,
        })
    }

    /// 授权地址；`state` 先写入缓存，值为 `binding`（租户、用户类型、平台与社交客户端，登录时须一致；
    /// JustAuth 的值为 state 本身）。小程序没有授权地址（JustAuth 抛 `UnsupportedOperationException`），返回 `None`。
    pub(crate) async fn authorize(
        &self,
        redis: &RedisConnection,
        state: &str,
        binding: &str,
    ) -> yudao_framework::Result<Option<String>> {
        let client_id = Some(encode(&self.config.client_id));
        let redirect_uri = self.config.redirect_uri.clone();
        let state_param = Some(state.to_string());
        let url = match self.source {
            Source::WeChatMiniProgram | Source::Alipay => return Ok(None),
            Source::Gitee => build_url(
                &default_authorize(
                    "https://gitee.com/oauth/authorize",
                    client_id,
                    redirect_uri,
                    state_param,
                ),
                &[("scope", Some("user_info".to_string()))],
            ),
            Source::Qq => build_url(
                &default_authorize(
                    "https://graph.qq.com/oauth2.0/authorize",
                    client_id,
                    redirect_uri,
                    state_param,
                ),
                &[("scope", Some("get_user_info".to_string()))],
            ),
            Source::Weibo => build_url(
                &default_authorize(
                    "https://api.weibo.com/oauth2/authorize",
                    client_id,
                    redirect_uri,
                    state_param,
                ),
                &[("scope", Some("all".to_string()))],
            ),
            Source::DingTalkV2 => build_url(
                "https://login.dingtalk.com/oauth2/challenge.htm",
                &[
                    ("response_type", Some("code".to_string())),
                    ("client_id", client_id),
                    ("scope", Some("openid".to_string())),
                    ("redirect_uri", redirect_uri),
                    ("prompt", Some("consent".to_string())),
                    ("org_type", None),
                    ("corpId", None),
                    ("exclusiveLogin", Some("false".to_string())),
                    ("exclusiveCorpId", None),
                    ("state", state_param),
                ],
            ),
            Source::WeChatEnterprise => build_url(
                "https://open.work.weixin.qq.com/wwopen/sso/qrConnect",
                &[
                    ("appid", client_id),
                    ("agentid", self.config.agent_id.as_deref().map(encode)),
                    ("redirect_uri", redirect_uri),
                    ("state", state_param),
                    ("lang", Some("zh".to_string())),
                ],
            ),
            Source::WeChatOpen => build_url(
                "https://open.weixin.qq.com/connect/qrconnect",
                &[
                    ("response_type", Some("code".to_string())),
                    ("appid", client_id),
                    ("redirect_uri", redirect_uri),
                    ("scope", Some("snsapi_login".to_string())),
                    ("state", state_param),
                ],
            ),
            Source::WeChatMp => build_url(
                "https://open.weixin.qq.com/connect/oauth2/authorize",
                &[
                    ("appid", client_id),
                    // JustAuth `GlobalAuthUtils.urlEncode(null)` 返回 null
                    ("redirect_uri", redirect_uri.as_deref().map(encode)),
                    ("response_type", Some("code".to_string())),
                    ("scope", Some("snsapi_userinfo".to_string())),
                    ("state", Some(format!("{state}#wechat_redirect"))),
                ],
            ),
        };
        state::save(redis, state, binding).await?;
        Ok(Some(url))
    }

    /// JustAuth `login`：校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。Redis 故障作为系统异常返回。
    /// state 的值等于 `binding`（生成授权地址时的租户、用户类型、平台与社交客户端）时原子删除并通过，不等时不删除。
    pub(crate) async fn login(
        &self,
        redis: &RedisConnection,
        code: Option<&str>,
        state: Option<&str>,
        binding: &str,
    ) -> yudao_framework::Result<Result<AuthUser, AuthError>> {
        let code = code.unwrap_or_default();
        if code.is_empty() {
            return Ok(Err(AuthError::status(status::ILLEGAL_CODE, self.source)));
        }
        if !self.source.ignore_check_state() {
            let state = state.unwrap_or_default();
            let cached = !state.is_empty() && state::take(redis, state, binding).await?;
            if !cached {
                return Ok(Err(AuthError::status(status::ILLEGAL_STATUS, self.source)));
            }
        }
        Ok(match self.source {
            Source::DingTalkV2 => self.dingtalk_login(code).await,
            Source::WeChatEnterprise => self.wecom_login(code).await,
            Source::WeChatMp => self.wechat_mp_login(code).await,
            Source::WeChatMiniProgram => self.wechat_mini_program_login(code).await,
            // 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
            Source::Gitee | Source::WeChatOpen | Source::Qq | Source::Weibo | Source::Alipay => {
                Err(AuthError::failure(
                    "暂不支持该平台的授权码登录",
                    self.source,
                ))
            }
        })
    }
}

/// `AuthDefaultRequest#authorize`。
fn default_authorize(
    base: &str,
    client_id: Option<String>,
    redirect_uri: Option<String>,
    state: Option<String>,
) -> String {
    build_url(
        base,
        &[
            ("response_type", Some("code".to_string())),
            ("client_id", client_id),
            ("redirect_uri", redirect_uri),
            ("state", state),
        ],
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(redirect_uri: Option<&str>) -> AuthConfig {
        AuthConfig {
            client_id: "app&id".to_string(),
            client_secret: "secret".to_string(),
            agent_id: None,
            redirect_uri: redirect_uri.map(str::to_string),
        }
    }

    #[test]
    fn constructor_checks_follow_justauth() {
        let http = SocialHttp::new().unwrap();
        let error = AuthRequest::new(&http, Source::Gitee, config(None))
            .err()
            .unwrap();
        assert_eq!(
            error,
            AuthError {
                code: 5006,
                msg: "Illegal redirect uri [GITEE]".to_string()
            }
        );
        assert!(AuthRequest::new(&http, Source::Gitee, config(Some("ftp://x"))).is_err());
        assert!(AuthRequest::new(&http, Source::Gitee, config(Some("https%3A%2F%2Fx"))).is_ok());
        // 钉钉、企业微信、公众号、小程序忽略回调地址
        assert!(AuthRequest::new(&http, Source::DingTalkV2, config(None)).is_ok());
        let error = AuthRequest::new(&http, Source::WeChatEnterprise, config(None))
            .err()
            .unwrap();
        assert_eq!(error.msg, "Parameter incomplete [WECHAT_ENTERPRISE]");
        let mut empty = config(None);
        empty.client_secret.clear();
        let error = AuthRequest::new(&http, Source::DingTalkV2, empty)
            .err()
            .unwrap();
        assert_eq!(error.code, 5002);
    }

    #[test]
    fn platform_messages_do_not_reach_auth_errors() {
        let object = |value: Value| value.as_object().unwrap().clone();
        let http = SocialHttp::new().unwrap();
        let request = AuthRequest::new(&http, Source::WeChatEnterprise, {
            let mut config = config(None);
            config.agent_id = Some("1".into());
            config
        })
        .unwrap();
        let error = request
            .wecom_check(&object(serde_json::json!({
                "errcode": 40001, "errmsg": "invalid credential, hint: [abc], from ip: 1.2.3.4"
            })))
            .unwrap_err();
        assert_eq!(
            error,
            AuthError {
                code: 5000,
                msg: "社交平台返回错误（错误码 40001） [WECHAT_ENTERPRISE]".into()
            }
        );
        let error = AuthRequest::wechat_mp_check(&object(serde_json::json!({
            "errcode": 40029, "errmsg": "invalid code, rid: 6123"
        })))
        .unwrap_err();
        assert_eq!(
            error,
            AuthError {
                code: 40029,
                msg: "社交平台返回错误（错误码 40029）".into()
            }
        );
    }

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
