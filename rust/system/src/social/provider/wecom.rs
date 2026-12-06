//! 企业微信（扫码），对应 JustAuth `AuthWeChatEnterpriseQrcodeRequest`。

use serde_json::{Map, Value};

use super::http::{get_int, get_string, platform_error, query};
use super::{AuthError, AuthRequest, AuthToken, AuthUser, status};

impl AuthRequest<'_> {
    /// `AbstractAuthWeChatEnterpriseRequest#checkResponse`：`errcode` 非 0 时失败。
    pub(super) fn wecom_check(&self, object: &Map<String, Value>) -> Result<(), AuthError> {
        let errcode = get_int(object, "errcode");
        if object.contains_key("errcode") && errcode != 0 {
            return Err(AuthError::failure(
                &platform_error(Some(&errcode.to_string())),
                self.source,
            ));
        }
        Ok(())
    }

    pub(super) async fn wecom_login(&self, code: &str) -> Result<AuthUser, AuthError> {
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
}
