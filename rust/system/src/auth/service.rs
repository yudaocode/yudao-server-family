//! 管理端认证，对应 Java `AdminAuthServiceImpl`。
//!
//! 登录流程不在事务内：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。

use sea_orm::TransactionTrait;
use yudao_framework::common::enums::{common_status, user_type};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::ClientInfo;
use yudao_framework::{Error, Result};

use super::dto::{
    AuthLoginReqVo, AuthLoginRespVo, AuthPermissionInfoRespVo, AuthQrcodeCreateRespVo,
    AuthQrcodePollReqVo, AuthQrcodePollRespVo, AuthRegisterReqVo, AuthResetPasswordReqVo,
    AuthSmsLoginReqVo, AuthSmsSendReqVo, AuthSocialLoginReqVo, MenuVo, UserVo,
};
use super::qrcode::{self, Polled};
use super::register;
use crate::Ctx;
use crate::entity::{menu, user as user_entity};
use crate::enums::error_code::{
    AUTH_LOGIN_BAD_CREDENTIALS, AUTH_LOGIN_CAPTCHA_CODE_ERROR, AUTH_LOGIN_USER_DISABLED,
    AUTH_MOBILE_NOT_EXISTS, AUTH_REGISTER_CAPTCHA_CODE_ERROR, AUTH_THIRD_LOGIN_NOT_BIND,
    USER_MOBILE_NOT_EXISTS, USER_NOT_EXISTS,
};
use crate::enums::sms_scene;
use crate::enums::{login_log_type, login_result, menu_type};
use crate::logger::login_log::{self, LoginLogCreate};
use crate::oauth2::client::CLIENT_ID_DEFAULT;
use crate::oauth2::token;
use crate::permission::service as permission;
use crate::sms::code as sms_code;
use crate::social::service as social;
use crate::user;

/// Java `LoginLogTypeEnum#LOGIN_QRCODE`：使用扫码登录。
const LOGIN_QRCODE: i64 = 105;

pub(crate) struct AuthService<'a> {
    ctx: &'a Ctx,
    tenant: TenantCtx,
    client: &'a ClientInfo,
    /// 当前登录用户编号（Java `DefaultDBFieldHandler` 取 `SecurityFrameworkUtils.getLoginUserId()`）：
    /// 写入登录日志的创建人、更新人与被删除令牌行的更新人。登录等免登录流程没有登录用户，为 `None`。
    operator: Option<String>,
}

impl<'a> AuthService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, tenant: TenantCtx, client: &'a ClientInfo) -> Self {
        Self {
            ctx,
            tenant,
            client,
            operator: None,
        }
    }

    /// 带上当前登录用户：自己登出时是本人，令牌管理强制退出时是执行操作的管理员。
    pub(crate) fn with_operator(mut self, operator: Option<String>) -> Self {
        self.operator = operator;
        self
    }

    /// 管理员的登录类日志（登录、短信登录、社交登录）。
    async fn log(
        &self,
        user_id: Option<i64>,
        username: &str,
        log_type: i64,
        result: i16,
    ) -> Result<()> {
        self.log_as(user_id, user_type::ADMIN, username, log_type, result)
            .await
    }

    /// Java `LoginLogServiceImpl#createLoginLog`：`user_type` 取日志主体的用户类型（登出时是令牌的用户类型）。
    async fn log_as(
        &self,
        user_id: Option<i64>,
        kind: i16,
        username: &str,
        log_type: i64,
        result: i16,
    ) -> Result<()> {
        login_log::create(
            &self.ctx.db,
            &self.tenant,
            self.client,
            LoginLogCreate {
                log_type,
                user_id,
                user_type: kind,
                username,
                result,
                operator: self.operator.clone(),
            },
        )
        .await?;
        if let Some(user_id) = user_id
            && result == login_result::SUCCESS
            && !matches!(
                log_type,
                login_log_type::LOGOUT_SELF | login_log_type::LOGOUT_DELETE
            )
        {
            user::repo::update_login(
                &self.ctx.db,
                &self.tenant,
                user_id,
                &self.client.ip,
                self.operator.clone(),
            )
            .await?;
        }
        Ok(())
    }

    /// Java `login`：验证码 → 账号密码 → 状态 → 记录日志并创建令牌。
    pub(super) async fn login(&self, request: AuthLoginReqVo) -> Result<AuthLoginRespVo> {
        let username = request.username.as_deref().unwrap_or_default();
        let password = request.password.as_deref().unwrap_or_default();
        if self.ctx.config.captcha_enable {
            let captcha = request.captcha_verification.as_deref().unwrap_or_default();
            if captcha.is_empty() {
                return Err(Error::invalid_param("验证码不能为空"));
            }
            if let Err(message) =
                yudao_framework::captcha::verification(&self.ctx.redis, captcha).await?
            {
                self.log(
                    None,
                    username,
                    login_log_type::LOGIN_USERNAME,
                    login_result::CAPTCHA_CODE_ERROR,
                )
                .await?;
                return Err(Error::service_args(
                    AUTH_LOGIN_CAPTCHA_CODE_ERROR,
                    &[&message],
                ));
            }
        }

        let user = user::repo::select_by_username(&self.ctx.db, &self.tenant, username).await?;
        let Some(user) = user else {
            self.log(
                None,
                username,
                login_log_type::LOGIN_USERNAME,
                login_result::BAD_CREDENTIALS,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_BAD_CREDENTIALS));
        };
        if !password_matches(password, &user.password) {
            self.log(
                Some(user.id),
                username,
                login_log_type::LOGIN_USERNAME,
                login_result::BAD_CREDENTIALS,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_BAD_CREDENTIALS));
        }
        if user.status == common_status::DISABLE {
            self.log(
                Some(user.id),
                username,
                login_log_type::LOGIN_USERNAME,
                login_result::USER_DISABLED,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_USER_DISABLED));
        }
        if let Some(social_type) = request.social_type {
            // 登录时绑定社交用户：此时没有登录用户，绑定记录的创建者为空（与 Java 一致）
            social::bind_social_user(
                self.ctx,
                &self.tenant,
                user.id,
                user_type::ADMIN,
                social_type,
                request.social_code.as_deref().unwrap_or_default(),
                request.social_state.as_deref().unwrap_or_default(),
                None,
                social::BindPurpose::Login,
            )
            .await?;
        }

        self.log(
            Some(user.id),
            username,
            login_log_type::LOGIN_USERNAME,
            login_result::SUCCESS,
        )
        .await?;
        let token = token::create_access_token(
            self.ctx,
            &self.tenant,
            user.id,
            user_type::ADMIN,
            CLIENT_ID_DEFAULT,
            self.operator.as_deref(),
        )
        .await?;
        Ok(token.into())
    }

    /// Java `register`：校验验证码 → 写用户（开关、额度、账号唯一）→ 记录登录日志并创建令牌。验证码不通过时不写
    /// 登录日志（与登录不同）。不在事务内：用户写入后令牌创建失败，用户仍保留（同 Java）。
    pub(super) async fn register(&self, request: AuthRegisterReqVo) -> Result<AuthLoginRespVo> {
        // 1. 校验验证码
        self.validate_register_captcha(request.captcha_verification.as_deref())
            .await?;
        // 2. 写用户：校验开关、租户额度与账号唯一
        let username = request.username.as_deref().unwrap_or_default();
        let password = request.password.as_deref().unwrap_or_default();
        let user = register::register_user(
            &self.ctx.db,
            &self.tenant,
            username,
            request.nickname.as_deref().unwrap_or_default(),
            user::service::encode_password(password)?,
            self.operator.clone(),
        )
        .await?;
        // 3. 创建令牌，记录登录日志
        self.create_token_after_login_success(&user, username, login_log_type::LOGIN_USERNAME)
            .await
    }

    /// Java `validateCaptcha(AuthRegisterReqVO)`：验证码开启时先要求非空（缺失为参数错误 400），再校验票据。
    async fn validate_register_captcha(&self, captcha: Option<&str>) -> Result<()> {
        if !self.ctx.config.captcha_enable {
            return Ok(());
        }
        let captcha = captcha.unwrap_or_default();
        if captcha.is_empty() {
            return Err(Error::invalid_param("验证码不能为空"));
        }
        if let Err(message) =
            yudao_framework::captcha::verification(&self.ctx.redis, captcha).await?
        {
            return Err(Error::service_args(
                AUTH_REGISTER_CAPTCHA_CODE_ERROR,
                &[&message],
            ));
        }
        Ok(())
    }

    /// Java `createAuthQrcode`：生成二维码编号与电脑领取凭证，Redis 只保存凭证摘要。
    pub(super) async fn create_auth_qrcode(&self) -> Result<AuthQrcodeCreateRespVo> {
        let created = qrcode::create(self.ctx, &self.tenant).await?;
        Ok(AuthQrcodeCreateRespVo {
            qrcode_id: created.qrcode_id,
            secret: created.secret,
            qr_content: created.qr_content,
            expires_in: qrcode::EXPIRE_SECONDS,
        })
    }

    /// Java `confirmAuthQrcode`：手机端以登录用户确认。
    pub(super) async fn confirm_auth_qrcode(&self, qrcode_id: &str, user_id: i64) -> Result<()> {
        qrcode::confirm(self.ctx, &self.tenant, qrcode_id, user_id).await
    }

    /// Java `qrcodeLogin`：校验领取凭证；等待确认时只返回状态，已确认时二维码被原子删除，再取用户、记录登录日志并
    /// 创建令牌（用户已被删除报用户不存在，二维码已被消费）。
    pub(super) async fn qrcode_login(
        &self,
        request: AuthQrcodePollReqVo,
    ) -> Result<AuthQrcodePollRespVo> {
        let polled = qrcode::poll(
            self.ctx,
            &self.tenant,
            request.qrcode_id.as_deref().unwrap_or_default(),
            request.secret.as_deref().unwrap_or_default(),
        )
        .await?;
        let Polled::Confirmed(user_id) = polled else {
            return Ok(AuthQrcodePollRespVo {
                status: qrcode::STATUS_WAITING,
                login: None,
            });
        };
        // Java `@DataPermission(enable = false)` + `userService.getUser`
        let user = user::repo::select_by_id(&self.ctx.db, &self.tenant, user_id)
            .await?
            .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
        let login = self
            .create_token_after_login_success(&user, &user.username, LOGIN_QRCODE)
            .await?;
        Ok(AuthQrcodePollRespVo {
            status: qrcode::STATUS_CONFIRMED,
            login: Some(login),
        })
    }

    /// Java `createTokenAfterLoginSuccess`：统一校验用户状态（禁用记失败日志并拒绝），记录成功日志（同时更新最后
    /// 登录信息）并创建访问令牌。
    async fn create_token_after_login_success(
        &self,
        user: &user_entity::Model,
        username: &str,
        log_type: i64,
    ) -> Result<AuthLoginRespVo> {
        if user.status == common_status::DISABLE {
            self.log(
                Some(user.id),
                username,
                log_type,
                login_result::USER_DISABLED,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_USER_DISABLED));
        }
        self.log(Some(user.id), username, log_type, login_result::SUCCESS)
            .await?;
        let token = token::create_access_token(
            self.ctx,
            &self.tenant,
            user.id,
            user_type::ADMIN,
            CLIENT_ID_DEFAULT,
            self.operator.as_deref(),
        )
        .await?;
        Ok(token.into())
    }

    /// Java `getAuthorizeUrl`（`social-auth-redirect`）：管理员类型的社交客户端。
    pub(super) async fn social_authorize_url(
        &self,
        social_type: i32,
        redirect_uri: String,
    ) -> Result<String> {
        social::get_authorize_url(
            self.ctx,
            &self.tenant,
            social_type,
            user_type::ADMIN,
            redirect_uri,
        )
        .await
    }

    /// Java `socialLogin`：授权码换取社交用户 → 绑定的管理员 → 状态 → 记录日志并创建令牌。
    /// 登录日志的账号字段记用户名。
    pub(super) async fn social_login(
        &self,
        request: AuthSocialLoginReqVo,
    ) -> Result<AuthLoginRespVo> {
        let social_user = social::get_social_user_by_code(
            self.ctx,
            &self.tenant,
            user_type::ADMIN,
            request.r#type.unwrap_or_default(),
            request.code.as_deref().unwrap_or_default(),
            request.state.as_deref().unwrap_or_default(),
        )
        .await?;
        let Some(user_id) = social_user.user_id else {
            return Err(Error::service(AUTH_THIRD_LOGIN_NOT_BIND));
        };
        let user = user::repo::select_by_id(&self.ctx.db, &self.tenant, user_id)
            .await?
            .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
        if user.status == common_status::DISABLE {
            self.log(
                Some(user.id),
                &user.username,
                login_log_type::LOGIN_SOCIAL,
                login_result::USER_DISABLED,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_USER_DISABLED));
        }
        self.log(
            Some(user.id),
            &user.username,
            login_log_type::LOGIN_SOCIAL,
            login_result::SUCCESS,
        )
        .await?;
        let token = token::create_access_token(
            self.ctx,
            &self.tenant,
            user.id,
            user_type::ADMIN,
            CLIENT_ID_DEFAULT,
            self.operator.as_deref(),
        )
        .await?;
        Ok(token.into())
    }

    /// Java `sendSmsCode`：找回密码场景先校验图形验证码（开启时）；手机号须属于本租户的管理员。
    pub(super) async fn send_sms_code(&self, request: AuthSmsSendReqVo) -> Result<()> {
        let scene = request.scene.unwrap_or_default();
        if scene == sms_scene::ADMIN_MEMBER_RESET_PASSWORD && self.ctx.config.captcha_enable {
            let captcha = request.captcha_verification.as_deref().unwrap_or_default();
            if captcha.is_empty() {
                return Err(Error::invalid_param("验证码不能为空"));
            }
            if let Err(message) =
                yudao_framework::captcha::verification(&self.ctx.redis, captcha).await?
            {
                return Err(Error::service_args(
                    AUTH_REGISTER_CAPTCHA_CODE_ERROR,
                    &[&message],
                ));
            }
        }
        let mobile = request.mobile.as_deref().unwrap_or_default();
        if user::repo::select_by_mobile(&self.ctx.db, &self.tenant, mobile)
            .await?
            .is_none()
        {
            return Err(Error::service(AUTH_MOBILE_NOT_EXISTS));
        }
        sms_code::send_sms_code(self.ctx, &self.tenant, mobile, scene, &self.client.ip).await
    }

    /// Java `smsLogin`：先使用验证码，再按手机号取用户；禁用用户记录失败日志并拒绝（Java
    /// `createTokenAfterLoginSuccess` 统一校验）。登录日志的账号字段记手机号。
    pub(super) async fn sms_login(&self, request: AuthSmsLoginReqVo) -> Result<AuthLoginRespVo> {
        let mobile = request.mobile.as_deref().unwrap_or_default();
        let code = request.code.as_deref().unwrap_or_default();
        sms_code::use_sms_code(
            self.ctx,
            &self.tenant,
            mobile,
            sms_scene::ADMIN_MEMBER_LOGIN,
            code,
            &self.client.ip,
        )
        .await?;
        let user = user::repo::select_by_mobile(&self.ctx.db, &self.tenant, mobile)
            .await?
            .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
        if user.status == common_status::DISABLE {
            self.log(
                Some(user.id),
                mobile,
                login_log_type::LOGIN_MOBILE,
                login_result::USER_DISABLED,
            )
            .await?;
            return Err(Error::service(AUTH_LOGIN_USER_DISABLED));
        }
        self.log(
            Some(user.id),
            mobile,
            login_log_type::LOGIN_MOBILE,
            login_result::SUCCESS,
        )
        .await?;
        let token = token::create_access_token(
            self.ctx,
            &self.tenant,
            user.id,
            user_type::ADMIN,
            CLIENT_ID_DEFAULT,
            self.operator.as_deref(),
        )
        .await?;
        Ok(token.into())
    }

    /// Java `resetPassword`（`@Transactional`）：手机号须属于本租户的管理员，使用验证码后改密码（不吊销
    /// 已有令牌，同 Java）。验证码认领与改密码在同一事务：用户在此期间被删除（更新 0 行，Java
    /// `validateUserExists` 报用户不存在）或写库失败时整体回滚，验证码仍可再用。验证码的查询与认领都限定
    /// 本租户签发的（`sms::code`），与改密码同一事务。
    pub(super) async fn reset_password(&self, request: AuthResetPasswordReqVo) -> Result<()> {
        let mobile = request.mobile.as_deref().unwrap_or_default();
        let user = user::repo::select_by_mobile(&self.ctx.db, &self.tenant, mobile)
            .await?
            .ok_or_else(|| Error::service(USER_MOBILE_NOT_EXISTS))?;
        let encoded =
            user::service::encode_password(request.password.as_deref().unwrap_or_default())?;
        let txn = self.ctx.db.begin().await?;
        sms_code::use_sms_code_in(
            self.ctx,
            &txn,
            &self.tenant,
            mobile,
            sms_scene::ADMIN_MEMBER_RESET_PASSWORD,
            request.code.as_deref().unwrap_or_default(),
            &self.client.ip,
        )
        .await?;
        if user::repo::update_password(&txn, &self.tenant, user.id, &encoded).await? == 0 {
            return Err(Error::service(USER_NOT_EXISTS));
        }
        txn.commit().await?;
        Ok(())
    }

    /// Java `logout(token, logType)` 与 `createLogoutLog`：令牌不存在时什么都不做；存在时删除令牌并按 `log_type`
    /// 记录登出日志（自己登出 `LOGOUT_SELF`，令牌管理强制退出 `LOGOUT_DELETE`），不更新最后登录信息。
    ///
    /// 日志主体是被撤销令牌的用户编号与用户类型；用户名只对管理员令牌按编号查（会员令牌 Java 取
    /// `MemberService#getMemberUserMobile`，Mini 没有会员模块，为 null，落库为列默认值空串）。
    /// 创建人、更新人与访问令牌行的删除人取 [`Self::with_operator`] 给出的当前登录用户。
    pub(crate) async fn logout(&self, access_token: &str, log_type: i64) -> Result<()> {
        let Some(removed) = token::remove_access_token(
            self.ctx,
            &self.tenant,
            access_token,
            self.operator.as_deref(),
        )
        .await?
        else {
            return Ok(());
        };
        let username = if removed.user_type == user_type::ADMIN {
            user::repo::select_by_id(&self.ctx.db, &self.tenant, removed.user_id)
                .await?
                .map(|user| user.username)
                .unwrap_or_default()
        } else {
            String::new()
        };
        self.log_as(
            Some(removed.user_id),
            removed.user_type,
            &username,
            log_type,
            login_result::SUCCESS,
        )
        .await
    }

    /// 过期时删除行的 `updater` 取 [`Self::with_operator`] 给出的登录用户（请求带有效访问令牌时），没有时为 NULL。
    pub(super) async fn refresh_token(&self, refresh_token: &str) -> Result<AuthLoginRespVo> {
        let token = token::refresh_access_token(
            self.ctx,
            &self.tenant,
            refresh_token,
            CLIENT_ID_DEFAULT,
            self.operator.as_deref(),
        )
        .await?;
        Ok(token.into())
    }

    /// Java `AuthController#getPermissionInfo`。
    pub(super) async fn permission_info(
        &self,
        user_id: i64,
    ) -> Result<Option<AuthPermissionInfoRespVo>> {
        let db = &self.ctx.db;
        let Some(user) = user::repo::select_by_id(db, &self.tenant, user_id).await? else {
            return Ok(None);
        };
        let role_ids = permission::user_role_ids(db, &self.tenant, user_id).await?;
        if role_ids.is_empty() {
            return Ok(Some(AuthPermissionInfoRespVo {
                user: UserVo::from(&user),
                roles: Vec::new(),
                permissions: Vec::new(),
                menus: Vec::new(),
            }));
        }
        let mut roles = permission::roles_by_ids(db, &self.tenant, &role_ids).await?;
        roles.retain(|role| role.status == common_status::ENABLE);
        let menu_ids = permission::role_menu_ids(db, &self.tenant, &roles).await?;
        let menus = permission::menus_by_ids(db, &menu_ids).await?;
        let menus = permission::filter_disable_menus(menus);
        Ok(Some(AuthPermissionInfoRespVo {
            user: UserVo::from(&user),
            roles: distinct(roles.iter().map(|role| role.code.clone())),
            permissions: distinct(menus.iter().map(|menu| menu.permission.clone())),
            menus: build_menu_tree(menus),
        }))
    }
}

/// Spring `BCryptPasswordEncoder#matches`：哈希格式不合法时返回 false。
fn password_matches(raw: &str, encoded: &str) -> bool {
    !encoded.is_empty() && bcrypt::verify(raw, encoded).unwrap_or(false)
}

/// Java `convertSet`（HashSet，无序）：这里按首次出现顺序去重。
fn distinct(values: impl Iterator<Item = String>) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    values.filter(|value| seen.insert(value.clone())).collect()
}

/// Java `AuthConvert#buildMenuTree`：去掉按钮，按 `sort` 稳定排序，挂到父节点下；找不到父节点的丢弃。
pub(crate) fn build_menu_tree(mut menus: Vec<menu::Model>) -> Vec<MenuVo> {
    menus.retain(|menu| menu.r#type != menu_type::BUTTON);
    menus.sort_by_key(|menu| menu.sort);
    let ids: std::collections::HashSet<i64> = menus.iter().map(|menu| menu.id).collect();
    for menu in &menus {
        if menu.parent_id != menu_type::ID_ROOT && !ids.contains(&menu.parent_id) {
            tracing::info!(
                id = menu.id,
                parent_id = menu.parent_id,
                "[buildRouterTree] 找不到父资源"
            );
        }
    }
    fn children_of(parent: i64, menus: &[menu::Model], depth: usize) -> Vec<MenuVo> {
        menus
            .iter()
            .filter(|menu| menu.parent_id == parent && menu.id != parent)
            .map(|menu| {
                let mut node = MenuVo::from(menu);
                if depth < menus.len() {
                    let children = children_of(menu.id, menus, depth + 1);
                    if !children.is_empty() {
                        node.children = Some(children);
                    }
                }
                node
            })
            .collect()
    }
    children_of(menu_type::ID_ROOT, &menus, 0)
}

#[cfg(test)]
mod tests {
    use chrono::NaiveDateTime;

    use super::{build_menu_tree, password_matches};
    use crate::entity::menu::Model;

    fn menu(id: i64, parent_id: i64, kind: i16, sort: i32) -> Model {
        Model {
            id,
            name: format!("m{id}"),
            permission: String::new(),
            r#type: kind,
            sort,
            parent_id,
            path: None,
            icon: None,
            component: None,
            component_name: None,
            status: 0,
            visible: true,
            keep_alive: true,
            always_show: true,
            creator: None,
            create_time: NaiveDateTime::default(),
            updater: None,
            update_time: NaiveDateTime::default(),
        }
    }

    #[test]
    fn menu_tree_follows_java() {
        let tree = build_menu_tree(vec![
            menu(1, 0, 1, 2),
            menu(2, 0, 1, 1),
            menu(3, 1, 2, 1),
            menu(4, 3, 3, 0),
            menu(5, 42, 2, 0),
        ]);
        let json = serde_json::to_value(&tree).unwrap();
        assert_eq!(json[0]["id"], 2);
        assert!(json[0]["children"].is_null());
        assert_eq!(json[1]["id"], 1);
        assert_eq!(json[1]["children"][0]["id"], 3);
        assert!(json[1]["children"][0]["children"].is_null());
        assert_eq!(tree.len(), 2);
    }

    /// 种子数据里 admin 的密码是 `admin123`，strength 4 的 `$2a$` 哈希。
    #[test]
    fn bcrypt_matches_spring_hash() {
        let hash = bcrypt::hash_with_salt("admin123", 4, [7u8; 16])
            .unwrap()
            .format_for_version(bcrypt::Version::TwoA);
        assert!(password_matches("admin123", &hash));
        assert!(!password_matches("admin1234", &hash));
        assert!(!password_matches("admin123", "not-a-hash"));
    }
}
