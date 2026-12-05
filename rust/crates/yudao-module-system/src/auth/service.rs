//! 管理端认证，对应 Java `AdminAuthServiceImpl`。
//!
//! 登录流程不在事务内：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。

use yudao_framework::security::user_type;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::ClientInfo;
use yudao_framework::{Error, Result};

use super::dto::{AuthLoginReqVo, AuthLoginRespVo, AuthPermissionInfoRespVo, MenuVo, UserVo};
use crate::Ctx;
use crate::entity::menu;
use crate::enums::{common_status, login_log_type, login_result, menu_type};
use crate::error_code::{
    AUTH_LOGIN_BAD_CREDENTIALS, AUTH_LOGIN_CAPTCHA_CODE_ERROR, AUTH_LOGIN_USER_DISABLED,
};
use crate::logger::login_log::{self, LoginLogCreate};
use crate::oauth2::client::CLIENT_ID_DEFAULT;
use crate::oauth2::token;
use crate::permission::service as permission;
use crate::user;

pub(super) struct AuthService<'a> {
    ctx: &'a Ctx,
    tenant: TenantCtx,
    client: &'a ClientInfo,
}

impl<'a> AuthService<'a> {
    pub(super) fn new(ctx: &'a Ctx, tenant: TenantCtx, client: &'a ClientInfo) -> Self {
        Self {
            ctx,
            tenant,
            client,
        }
    }

    async fn log(
        &self,
        user_id: Option<i64>,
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
                username,
                result,
            },
        )
        .await?;
        if let Some(user_id) = user_id
            && result == login_result::SUCCESS
            && log_type != login_log_type::LOGOUT_SELF
        {
            user::repo::update_login(&self.ctx.db, &self.tenant, user_id, &self.client.ip).await?;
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
        if request.social_type.is_some() {
            // 社交账号绑定属于社交登录模块（第 D 批），未实现前明确拒绝，不静默忽略
            return Err(Error::service(
                yudao_framework::error::global::NOT_IMPLEMENTED,
            ));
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
        )
        .await?;
        Ok(token.into())
    }

    /// Java `logout`：令牌不存在时什么都不做；存在时删除令牌并记录登出日志。
    pub(super) async fn logout(&self, access_token: &str) -> Result<()> {
        let Some(removed) =
            token::remove_access_token(self.ctx, &self.tenant, access_token).await?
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
        self.log(
            Some(removed.user_id),
            &username,
            login_log_type::LOGOUT_SELF,
            login_result::SUCCESS,
        )
        .await
    }

    pub(super) async fn refresh_token(&self, refresh_token: &str) -> Result<AuthLoginRespVo> {
        let token =
            token::refresh_access_token(self.ctx, &self.tenant, refresh_token, CLIENT_ID_DEFAULT)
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
