//! 微信公众号，对应 JustAuth `AuthWeChatMpRequest`。

use serde_json::{Map, Value};

use super::http::{get_int, get_string, platform_error, query};
use super::{AuthError, AuthRequest, AuthToken, AuthUser};

impl AuthRequest<'_> {
    /// `AuthWeChatMpRequest#checkResponse`：只要有 `errcode` 就失败（包括 0），错误码取平台的，文案为本地文案，无后缀。
    pub(super) fn wechat_mp_check(object: &Map<String, Value>) -> Result<(), AuthError> {
        if object.contains_key("errcode") {
            let errcode = get_int(object, "errcode");
            return Err(AuthError::plain(
                errcode,
                platform_error(Some(&errcode.to_string())),
            ));
        }
        Ok(())
    }

    pub(super) async fn wechat_mp_login(&self, code: &str) -> Result<AuthUser, AuthError> {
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
}
