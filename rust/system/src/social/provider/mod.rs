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
//! 文件：`types`（平台、状态码、授权失败、令牌与用户）、`config`（授权配置）、`authorize`（授权地址）、`http`（协议
//! 客户端与取值助手）、`state`（授权 state 缓存），以及各平台的授权码登录 `dingtalk`、`wecom`、`wechat_mp`、
//! `wechat_mini_program`；本文件是平台工厂：构造授权请求并按平台分派登录。

use yudao_framework::redis::RedisConnection;

mod authorize;
mod config;
mod dingtalk;
mod http;
mod state;
mod types;
mod wechat_mini_program;
mod wechat_mp;
mod wecom;

pub(crate) use config::AuthConfig;
pub(crate) use http::SocialHttp;
use types::status;
pub(crate) use types::{AuthError, AuthToken, AuthUser, Source};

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

#[cfg(test)]
mod tests {
    use serde_json::Value;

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
}
