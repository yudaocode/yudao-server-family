//! 请求上下文：认证相关请求头、登录用户、租户上下文与受保护接口的调用方，对应 Java `LoginUser`、
//! `TenantContextHolder`。

use axum::extract::FromRequestParts;
use axum::http::HeaderMap;
use axum::http::request::Parts;
use chrono::NaiveDateTime;

use crate::common::exception::{Error, ErrorCode, Result, global};

/// 请求头：认证令牌，值为 `Bearer {token}`。对应 `yudao.security.token-header`。
pub const TOKEN_HEADER: &str = "Authorization";

/// 查询参数：认证令牌，用于 WebSocket 等无法带请求头的场景。对应 `yudao.security.token-parameter`。
pub const TOKEN_PARAMETER: &str = "token";

/// 请求头：租户编号。
pub const TENANT_ID_HEADER: &str = "tenant-id";

/// 请求头：访问（切换）的租户编号。
pub const VISIT_TENANT_ID_HEADER: &str = "visit-tenant-id";

/// 用户类型，对应 Java `UserTypeEnum`。
pub mod user_type {
    pub const MEMBER: i16 = 1;
    pub const ADMIN: i16 = 2;
}

/// 登录用户，对应 Java `LoginUser`。
#[derive(Debug, Clone)]
pub struct LoginUser {
    pub id: i64,
    pub user_type: i16,
    pub tenant_id: i64,
    pub scopes: Vec<String>,
    pub expires_time: NaiveDateTime,
    /// 访问令牌里的用户信息（昵称、部门编号）。
    pub info: Vec<(String, String)>,
    /// 访问的租户编号（`visit-tenant-id`）。
    pub visit_tenant_id: Option<i64>,
}

/// 当前请求的租户上下文，对应 Java `TenantContextHolder`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TenantContext {
    /// 请求头 `tenant-id`，或登录用户所属租户。
    pub tenant_id: Option<i64>,
    /// 忽略租户：`@TenantIgnore` 的接口，或忽略租户的 URL 未传租户。
    pub ignore: bool,
}

impl TenantContext {
    /// 需要租户的接口取租户编号。守卫已保证存在；缺失时按 Java 返回 400。
    pub fn required(&self) -> Result<i64> {
        self.tenant_id.ok_or_else(|| Error::service(TENANT_MISSING))
    }

    /// 转为 repo 用的租户作用域：`@TenantIgnore` 的路由为 `Ignore`（Java `TenantIgnoreAspect`）。
    pub fn scope(&self) -> Result<crate::tenant::TenantCtx> {
        match (self.ignore, self.tenant_id) {
            (true, _) => Ok(crate::tenant::TenantCtx::Ignore("@TenantIgnore 接口")),
            (false, Some(id)) => Ok(crate::tenant::TenantCtx::Tenant(id)),
            (false, None) => Err(Error::service(TENANT_MISSING)),
        }
    }
}

/// 从请求头解析租户编号。非数字按未传处理（Java `NumberUtil.isNumber` 判定后 `Long.valueOf`）。
pub(super) fn header_long(headers: &HeaderMap, name: &str) -> Option<i64> {
    headers
        .get(name)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.trim().parse::<i64>().ok())
}

/// 完整请求路径（嵌套路由会去掉前缀，守卫需要完整路径判断排除规则）。
#[derive(Debug, Clone)]
pub(crate) struct RequestPath(pub(crate) String);

pub(super) const TENANT_MISSING: ErrorCode =
    ErrorCode::new(400, "请求的租户标识未传递，请进行排查");

/// handler 取登录用户：受保护路由上一定存在，缺失时返回 401。
impl<S: Send + Sync> FromRequestParts<S> for LoginUser {
    type Rejection = Error;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        parts
            .extensions
            .get::<LoginUser>()
            .cloned()
            .ok_or_else(|| Error::service(global::UNAUTHORIZED))
    }
}

/// handler 取租户上下文。
impl<S: Send + Sync> FromRequestParts<S> for TenantContext {
    type Rejection = Error;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        Ok(parts
            .extensions
            .get::<TenantContext>()
            .copied()
            .unwrap_or(TenantContext {
                tenant_id: None,
                ignore: false,
            }))
    }
}

/// 受保护接口的调用方：登录用户、租户作用域与请求信息。
#[derive(Debug, Clone)]
pub struct Caller {
    pub user: LoginUser,
    pub tenant: crate::tenant::TenantCtx,
    pub meta: crate::web::RequestMeta,
}

impl Caller {
    /// 审计字段 `creator`/`updater`，对应 Java `DefaultDBFieldHandler` 取登录用户编号。
    pub fn operator(&self) -> Option<String> {
        Some(self.user.id.to_string())
    }

    /// 是否在访问其它租户（`visit-tenant-id`）。
    pub fn is_visiting(&self) -> bool {
        self.user
            .visit_tenant_id
            .is_some_and(|visit| visit != self.user.tenant_id)
    }
}

impl<S: Send + Sync> FromRequestParts<S> for Caller {
    type Rejection = Error;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, Self::Rejection> {
        let user = LoginUser::from_request_parts(parts, state).await?;
        let tenant = TenantContext::from_request_parts(parts, state)
            .await?
            .scope()?;
        let meta = crate::web::RequestMeta::from_request_parts(parts, state)
            .await
            .unwrap_or_default();
        Ok(Self { user, tenant, meta })
    }
}
