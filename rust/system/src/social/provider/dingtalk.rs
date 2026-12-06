//! 钉钉（新版），对应 JustAuth `AuthDingTalkV2Request`。

use serde_json::Value;

use super::http::{get_int, get_string, platform_error};
use super::{AuthError, AuthRequest, AuthToken, AuthUser};

impl AuthRequest<'_> {
    pub(super) async fn dingtalk_login(&self, code: &str) -> Result<AuthUser, AuthError> {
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
}
