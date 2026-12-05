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
//! - 平台返回的错误只给本地文案与平台错误码（[`platform_error`]），平台的 `message`/`errmsg` 原文（微信、企业微信
//!   会附带 hint、调用方 IP、rid）不进入返回、审计与运行日志（JustAuth 回显平台文案，钉钉换取令牌失败时回显整个
//!   响应）。网络错误与非 JSON 响应给本地文案，详情（去掉请求地址）写运行日志。

use std::time::Duration;

use ::redis::AsyncCommands;
use serde::Serialize;
use serde_json::{Map, Value};
use yudao_framework::redis::RedisConnection;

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

/// 授权 state 的缓存键前缀与有效期（yaml `justauth.cache.prefix`、`timeout: 24h`）。
const STATE_KEY_PREFIX: &str = "social_auth_state:";
const STATE_TIMEOUT_SECS: u64 = 24 * 60 * 60;

/// 平台错误码的最大长度。
const PLATFORM_CODE_MAX_CHARS: usize = 64;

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

// ========== HTTP ==========

const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30);

/// 各平台共用的 HTTP 客户端：不跟随重定向，带超时。
#[derive(Clone)]
pub(crate) struct SocialHttp {
    client: reqwest::Client,
    base_override: Option<String>,
}

impl SocialHttp {
    pub(crate) fn new() -> Result<Self, reqwest::Error> {
        let client = reqwest::Client::builder()
            .connect_timeout(CONNECT_TIMEOUT)
            .timeout(REQUEST_TIMEOUT)
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        Ok(Self {
            client,
            base_override: None,
        })
    }

    /// 测试用：所有请求改发到 `base`（如 `http://127.0.0.1:8080`），路径与查询串不变，`Host` 头保留原域名。
    pub(crate) fn with_base_override(mut self, base: Option<String>) -> Self {
        self.base_override = base.map(|base| base.trim_end_matches('/').to_string());
        self
    }

    async fn send(
        &self,
        source: Source,
        method: reqwest::Method,
        host: &str,
        path_and_query: &str,
        headers: &[(&str, &str)],
        json_body: Option<String>,
    ) -> Result<Map<String, Value>, AuthError> {
        let mut request = match &self.base_override {
            Some(base) => self
                .client
                .request(method, format!("{base}{path_and_query}"))
                .header(reqwest::header::HOST, host),
            None => self
                .client
                .request(method, format!("https://{host}{path_and_query}")),
        };
        for (name, value) in headers {
            request = request.header(*name, *value);
        }
        if let Some(body) = json_body {
            request = request
                .header(reqwest::header::CONTENT_TYPE, "application/json")
                .body(body);
        }
        let text = match request.send().await {
            Ok(response) => response.text().await,
            Err(error) => Err(error),
        }
        .map_err(|error| {
            tracing::warn!(
                source = source.name(),
                error = %describe(error),
                "[social] 请求社交平台失败"
            );
            AuthError::failure("请求社交平台失败", source)
        })?;
        match serde_json::from_str::<Value>(&text) {
            Ok(Value::Object(object)) => Ok(object),
            _ => {
                tracing::warn!(
                    source = source.name(),
                    length = text.len(),
                    "[social] 社交平台的响应不是 JSON 对象"
                );
                Err(AuthError::failure("社交平台响应不是合法的 JSON", source))
            }
        }
    }
}

/// 错误链拼成一行，先去掉请求地址（查询串含密钥、令牌与授权码）。
fn describe(error: reqwest::Error) -> String {
    let error = error.without_url();
    let mut message = error.to_string();
    let mut source = std::error::Error::source(&error);
    while let Some(cause) = source {
        message.push_str(": ");
        message.push_str(&cause.to_string());
        source = cause.source();
    }
    message
}

/// 服务端请求的查询串（编码）。
fn query(path: &str, params: &[(&str, &str)]) -> String {
    let mut serializer = form_urlencoded::Serializer::new(String::new());
    for (key, value) in params {
        serializer.append_pair(key, value);
    }
    format!("{path}?{}", serializer.finish())
}

/// JustAuth `UrlBuilder#build()`：按添加顺序拼接，`None` 输出为 `key=`，不编码。
fn build_url(base: &str, params: &[(&str, Option<String>)]) -> String {
    let separator = if base.contains('?') { '&' } else { '?' };
    let params: Vec<String> = params
        .iter()
        .map(|(key, value)| format!("{key}={}", value.as_deref().unwrap_or_default()))
        .collect();
    format!("{base}{separator}{}", params.join("&"))
}

fn encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}

/// fastjson `getString`：字符串原样，其它标量转文本，`null`/缺失为 `None`。
fn get_string(object: &Map<String, Value>, key: &str) -> Option<String> {
    match object.get(key)? {
        Value::Null => None,
        Value::String(text) => Some(text.clone()),
        other => Some(other.to_string()),
    }
}

/// fastjson `getIntValue`：数字取整数部分，数字文本解析，其它为 0。
fn get_int(object: &Map<String, Value>, key: &str) -> i32 {
    match object.get(key) {
        Some(Value::Number(number)) => number
            .as_i64()
            .or_else(|| number.as_f64().map(|value| value as i64))
            .map_or(0, |value| value as i32),
        Some(Value::String(text)) => text.trim().parse().unwrap_or(0),
        _ => 0,
    }
}

/// 平台返回的错误：只给本地文案与平台错误码，不带平台的 `message`/`errmsg` 原文（其中有 hint、调用方 IP、
/// 请求编号等）。错误码只保留由字母、数字与 `.`、`_`、`-` 组成且不超过 [`PLATFORM_CODE_MAX_CHARS`] 的。
fn platform_error(code: Option<&str>) -> String {
    match code.filter(|code| is_platform_code(code)) {
        Some(code) => format!("社交平台返回错误（错误码 {code}）"),
        None => "社交平台返回错误".to_string(),
    }
}

fn is_platform_code(code: &str) -> bool {
    !code.is_empty()
        && code.len() <= PLATFORM_CODE_MAX_CHARS
        && code
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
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
        let mut redis = redis.clone();
        let _: () = redis
            .set_ex(
                format!("{STATE_KEY_PREFIX}{state}"),
                binding,
                STATE_TIMEOUT_SECS,
            )
            .await?;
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
            // 原子比较并删除：并发的同一 state 只有一个请求取到；另一租户、用户类型、平台或客户端的请求
            // 不通过，也不消耗该 state
            let cached = if state.is_empty() {
                false
            } else {
                let mut redis = redis.clone();
                let deleted: i64 = ::redis::Script::new(
                    "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
                )
                .key(format!("{STATE_KEY_PREFIX}{state}"))
                .arg(binding)
                .invoke_async(&mut redis)
                .await?;
                deleted == 1
            };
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

    // ---------- 钉钉（新版） ----------

    async fn dingtalk_login(&self, code: &str) -> Result<AuthUser, AuthError> {
        const HOST: &str = "api.dingtalk.com";
        let body = serde_json::json!({
            "grantType": "authorization_code",
            "clientId": self.config.client_id,
            "clientSecret": self.config.client_secret,
            "code": code,
        })
        .to_string();
        let object = self
            .http
            .send(
                self.source,
                reqwest::Method::POST,
                HOST,
                "/v1.0/oauth2/userAccessToken",
                &[],
                Some(body),
            )
            .await?;
        if !object.contains_key("accessToken") {
            let code = get_string(&object, "code");
            return Err(AuthError::failure(
                &platform_error(code.as_deref()),
                self.source,
            ));
        }
        let mut token = AuthToken {
            access_token: get_string(&object, "accessToken"),
            refresh_token: get_string(&object, "refreshToken"),
            expire_in: get_int(&object, "expireIn"),
            corp_id: get_string(&object, "corpId"),
            ..AuthToken::default()
        };
        let access_token = token.access_token.clone().unwrap_or_default();
        let user = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                "/v1.0/contact/users/me",
                &[("x-acs-dingtalk-access-token", access_token.as_str())],
                None,
            )
            .await?;
        token.open_id = get_string(&user, "openId");
        token.union_id = get_string(&user, "unionId");
        Ok(AuthUser {
            uuid: get_string(&user, "unionId"),
            nickname: get_string(&user, "nick"),
            avatar: get_string(&user, "avatarUrl"),
            token,
            raw_user_info: Some(Value::Object(user)),
        })
    }

    // ---------- 企业微信（扫码） ----------

    /// `AbstractAuthWeChatEnterpriseRequest#checkResponse`：`errcode` 非 0 时失败。
    fn wecom_check(&self, object: &Map<String, Value>) -> Result<(), AuthError> {
        let errcode = get_int(object, "errcode");
        if object.contains_key("errcode") && errcode != 0 {
            return Err(AuthError::failure(
                &platform_error(Some(&errcode.to_string())),
                self.source,
            ));
        }
        Ok(())
    }

    async fn wecom_login(&self, code: &str) -> Result<AuthUser, AuthError> {
        const HOST: &str = "qyapi.weixin.qq.com";
        let object = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                &query(
                    "/cgi-bin/gettoken",
                    &[
                        ("corpid", &self.config.client_id),
                        ("corpsecret", &self.config.client_secret),
                    ],
                ),
                &[],
                None,
            )
            .await?;
        self.wecom_check(&object)?;
        let token = AuthToken {
            access_token: get_string(&object, "access_token"),
            expire_in: get_int(&object, "expires_in"),
            code: Some(code.to_string()),
            ..AuthToken::default()
        };
        let access_token = token.access_token.clone().unwrap_or_default();
        let info = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                &query(
                    "/cgi-bin/user/getuserinfo",
                    &[("access_token", &access_token), ("code", code)],
                ),
                &[],
                None,
            )
            .await?;
        self.wecom_check(&info)?;
        if !info.contains_key("UserId") {
            return Err(AuthError::status(
                status::UNIDENTIFIED_PLATFORM,
                self.source,
            ));
        }
        let user_id = get_string(&info, "UserId");
        let user_ticket = get_string(&info, "user_ticket");
        let mut detail = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                &query(
                    "/cgi-bin/user/get",
                    &[
                        ("access_token", &access_token),
                        ("userid", user_id.as_deref().unwrap_or_default()),
                    ],
                ),
                &[],
                None,
            )
            .await?;
        self.wecom_check(&detail)?;
        if let Some(ticket) = user_ticket.filter(|ticket| !ticket.is_empty()) {
            let sensitive = self
                .http
                .send(
                    self.source,
                    reqwest::Method::POST,
                    HOST,
                    &query(
                        "/cgi-bin/auth/getuserdetail",
                        &[("access_token", &access_token)],
                    ),
                    &[],
                    Some(serde_json::json!({ "user_ticket": ticket }).to_string()),
                )
                .await?;
            self.wecom_check(&sensitive)?;
            detail.extend(sensitive);
        }
        Ok(AuthUser {
            uuid: user_id,
            nickname: get_string(&detail, "alias"),
            avatar: get_string(&detail, "avatar"),
            token,
            raw_user_info: Some(Value::Object(detail)),
        })
    }

    // ---------- 微信公众号 ----------

    /// `AuthWeChatMpRequest#checkResponse`：只要有 `errcode` 就失败（包括 0），错误码取平台的，文案为本地文案，无后缀。
    fn wechat_mp_check(object: &Map<String, Value>) -> Result<(), AuthError> {
        if object.contains_key("errcode") {
            let errcode = get_int(object, "errcode");
            return Err(AuthError::plain(
                errcode,
                platform_error(Some(&errcode.to_string())),
            ));
        }
        Ok(())
    }

    async fn wechat_mp_login(&self, code: &str) -> Result<AuthUser, AuthError> {
        const HOST: &str = "api.weixin.qq.com";
        let object = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                &query(
                    "/sns/oauth2/access_token",
                    &[
                        ("appid", &self.config.client_id),
                        ("secret", &self.config.client_secret),
                        ("code", code),
                        ("grant_type", "authorization_code"),
                    ],
                ),
                &[],
                None,
            )
            .await?;
        Self::wechat_mp_check(&object)?;
        let mut token = AuthToken {
            access_token: get_string(&object, "access_token"),
            refresh_token: get_string(&object, "refresh_token"),
            expire_in: get_int(&object, "expires_in"),
            open_id: get_string(&object, "openid"),
            scope: get_string(&object, "scope"),
            snapshot_user: get_int(&object, "is_snapshotuser") == 1,
            ..AuthToken::default()
        };
        let open_id = token.open_id.clone();
        if let Some(scope) = token.scope.as_deref()
            && !scope.is_empty()
            && !scope.contains("snsapi_userinfo")
        {
            // fastjson 序列化令牌：不输出 null，键按字母排序
            let raw = match serde_json::to_value(&token) {
                Ok(Value::Object(map)) => Value::Object(
                    map.into_iter()
                        .filter(|(_, value)| !value.is_null())
                        .collect(),
                ),
                _ => Value::Null,
            };
            return Ok(AuthUser {
                uuid: open_id,
                nickname: None,
                avatar: None,
                token,
                raw_user_info: Some(raw),
            });
        }
        let access_token = token.access_token.clone().unwrap_or_default();
        let user = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                HOST,
                &query(
                    "/sns/userinfo",
                    &[
                        ("access_token", &access_token),
                        ("openid", open_id.as_deref().unwrap_or_default()),
                        ("lang", "zh_CN"),
                    ],
                ),
                &[],
                None,
            )
            .await?;
        Self::wechat_mp_check(&user)?;
        if user.contains_key("unionid") {
            token.union_id = get_string(&user, "unionid");
        }
        Ok(AuthUser {
            uuid: open_id,
            nickname: get_string(&user, "nickname"),
            avatar: get_string(&user, "headimgurl"),
            token,
            raw_user_info: Some(Value::Object(user)),
        })
    }

    // ---------- 微信小程序 ----------

    async fn wechat_mini_program_login(&self, code: &str) -> Result<AuthUser, AuthError> {
        let object = self
            .http
            .send(
                self.source,
                reqwest::Method::GET,
                "api.weixin.qq.com",
                &query(
                    "/sns/jscode2session",
                    &[
                        ("appid", &self.config.client_id),
                        ("secret", &self.config.client_secret),
                        ("js_code", code),
                        ("grant_type", "authorization_code"),
                    ],
                ),
                &[],
                None,
            )
            .await?;
        let errcode = get_int(&object, "errcode");
        if errcode != 0 {
            return Err(AuthError::plain(
                errcode,
                platform_error(Some(&errcode.to_string())),
            ));
        }
        let open_id = get_string(&object, "openid");
        let token = AuthToken {
            open_id: open_id.clone(),
            union_id: get_string(&object, "unionid"),
            access_token: get_string(&object, "session_key"),
            ..AuthToken::default()
        };
        Ok(AuthUser {
            uuid: open_id,
            nickname: Some(String::new()),
            avatar: Some(String::new()),
            token,
            raw_user_info: None,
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
    fn url_builder_matches_justauth() {
        assert_eq!(
            build_url("https://a/b", &[("x", Some("1".into())), ("y", None)]),
            "https://a/b?x=1&y="
        );
        assert_eq!(
            build_url("https://a/b?x=1", &[("scope", Some("all".into()))]),
            "https://a/b?x=1&scope=all"
        );
        assert_eq!(
            query("/p", &[("code", "a b&c"), ("k", "中")]),
            "/p?code=a+b%26c&k=%E4%B8%AD"
        );
    }

    #[test]
    fn platform_error_keeps_only_code() {
        assert_eq!(
            platform_error(Some("40029")),
            "社交平台返回错误（错误码 40029）"
        );
        assert_eq!(
            platform_error(Some("Forbidden.AccessDenied_x-1")),
            "社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）"
        );
        // 错误码里混入自由文本、过长或缺失：只给本地文案
        assert_eq!(
            platform_error(Some("invalid code, hint: [abc]")),
            "社交平台返回错误"
        );
        assert_eq!(platform_error(Some("错误")), "社交平台返回错误");
        assert_eq!(platform_error(Some(&"a".repeat(65))), "社交平台返回错误");
        assert_eq!(platform_error(Some("")), "社交平台返回错误");
        assert_eq!(platform_error(None), "社交平台返回错误");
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

    #[test]
    fn fastjson_getters() {
        let object = serde_json::json!({"a": 1, "b": "2", "c": 3.9, "d": null, "e": true})
            .as_object()
            .unwrap()
            .clone();
        assert_eq!(get_string(&object, "a").as_deref(), Some("1"));
        assert_eq!(get_string(&object, "d"), None);
        assert_eq!(get_string(&object, "e").as_deref(), Some("true"));
        assert_eq!(get_int(&object, "b"), 2);
        assert_eq!(get_int(&object, "c"), 3);
        assert_eq!(get_int(&object, "missing"), 0);
    }
}
