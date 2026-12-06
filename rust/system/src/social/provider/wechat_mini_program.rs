//! 微信小程序，对应 JustAuth `AuthWechatMiniProgramRequest`。

use super::http::{get_int, get_string, platform_error, query};
use super::{AuthError, AuthRequest, AuthToken, AuthUser};

impl AuthRequest<'_> {
    pub(super) async fn wechat_mini_program_login(
        &self,
        code: &str,
    ) -> Result<AuthUser, AuthError> {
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
