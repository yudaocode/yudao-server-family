//! 授权地址：各平台的授权参数，对应 JustAuth `AuthDefaultRequest#authorize` 及各平台的覆写。

use yudao_framework::redis::RedisConnection;

use super::http::{build_url, encode};
use super::{AuthRequest, Source, state};

impl AuthRequest<'_> {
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
