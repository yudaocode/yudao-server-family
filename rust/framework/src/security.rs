//! 认证、租户与权限守卫，对应 Java `TokenAuthenticationFilter`、Spring Security 的 permitAll 规则、
//! `TenantContextWebFilter`、`TenantSecurityWebFilter` 和 `@PreAuthorize("@ss.hasPermission(...)")`。
//!
//! 处理顺序与 Java 过滤器顺序一致：
//! 1. [`authenticate`]（全局）：解析 `tenant-id` 请求头和访问令牌，令牌无效时按匿名处理；
//! 2. [`Access`] 的登录要求：受保护路由未登录返回 401；
//! 3. [`Access`] 的租户校验：越权访问其它租户返回 403，未传租户返回 400，租户无效按业务错误返回；
//! 4. [`permission`]：缺少权限返回 403（在参数绑定之前）；按 Java 先绑定参数再判权限的接口在 handler 里
//!    取完参数后调用 [`Authorize::has_permission`]。
//!
//! 令牌校验、权限判定、租户校验由 system 实现 [`SecurityBackend`]，server 注入。

use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;

use axum::Router;
use axum::extract::{FromRequestParts, Request, State};
use axum::http::request::Parts;
use axum::http::{HeaderMap, Uri};
use axum::middleware::{Next, from_fn, from_fn_with_state};
use axum::response::{IntoResponse, Response};
use axum::routing::MethodRouter;
use chrono::NaiveDateTime;

use crate::common::exception::{Error, ErrorCode, Result, global};

pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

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

/// 由业务模块实现的认证与授权能力。
pub trait SecurityBackend: Send + Sync + 'static {
    /// 校验访问令牌。令牌不存在或已过期时返回业务错误，由调用方按匿名处理。
    fn check_access_token<'a>(&'a self, token: &'a str) -> BoxFuture<'a, Result<LoginUser>>;

    /// 是否拥有任一权限，对应 `PermissionService#hasAnyPermissions`。
    fn has_any_permissions<'a>(
        &'a self,
        user: &'a LoginUser,
        tenant_id: Option<i64>,
        permissions: &'a [&'a str],
    ) -> BoxFuture<'a, Result<bool>>;

    /// 校验租户合法（存在、启用、未过期），对应 `TenantFrameworkService#validTenant`。
    fn valid_tenant(&self, tenant_id: i64) -> BoxFuture<'_, Result<()>>;
}

#[derive(Clone)]
pub struct Security(Arc<dyn SecurityBackend>);

impl Security {
    pub fn new(backend: impl SecurityBackend) -> Self {
        Self(Arc::new(backend))
    }

    /// 重新校验令牌（长连接心跳用）。
    pub(crate) async fn check_access_token(&self, token: &str) -> Result<LoginUser> {
        self.0.check_access_token(token).await
    }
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
fn header_long(headers: &HeaderMap, name: &str) -> Option<i64> {
    headers
        .get(name)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.trim().parse::<i64>().ok())
}

/// 取访问令牌，对应 Java `SecurityFrameworkUtils#obtainAuthorization`：
/// 先读请求头 `Authorization`，为空再读参数 `token`；没有可见字符时为 `None`；
/// 含 `Bearer ` 时取其后的部分并去掉首尾空白，否则原样返回。
pub fn bearer_token(headers: &HeaderMap, uri: &Uri) -> Option<String> {
    let raw = headers
        .get(TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .filter(|value| !value.is_empty())
        .map(ToOwned::to_owned)
        .or_else(|| {
            form_urlencoded::parse(uri.query().unwrap_or_default().as_bytes())
                .find(|(key, _)| key == TOKEN_PARAMETER)
                .map(|(_, value)| value.into_owned())
        })?;
    if raw.trim().is_empty() {
        return None;
    }
    let token = match raw.find("Bearer ") {
        Some(index) => raw[index + 7..].trim().to_owned(),
        None => raw,
    };
    Some(token)
}

/// 完整请求路径（嵌套路由会去掉前缀，守卫需要完整路径判断排除规则）。
#[derive(Debug, Clone)]
pub(crate) struct RequestPath(pub(crate) String);

/// 切换租户需要的权限，对应 Java `TenantVisitContextInterceptor`。
const VISIT_TENANT_PERMISSION: &str = "system:tenant:visit";
/// 不处理 `visit-tenant-id` 的路径前缀，对应 `yudao.tenant.ignore-visit-urls`。
const IGNORE_VISIT_PREFIXES: [&str; 2] =
    ["/admin-api/system/user/profile/", "/admin-api/system/auth/"];
const VISIT_FORBIDDEN: ErrorCode = ErrorCode::new(403, "您无权切换租户");

/// 全局中间件：解析租户请求头与访问令牌，写入请求扩展。
pub async fn authenticate(
    State(security): State<Security>,
    mut request: Request,
    next: Next,
) -> Response {
    let path = request.uri().path().to_owned();
    request.extensions_mut().insert(RequestPath(path));
    let header_tenant = header_long(request.headers(), TENANT_ID_HEADER);
    request.extensions_mut().insert(TenantContext {
        tenant_id: header_tenant,
        ignore: false,
    });
    if let Some(token) = bearer_token(request.headers(), request.uri()) {
        match security.0.check_access_token(&token).await {
            Ok(mut user) => {
                // 管理端接口只接受管理员令牌，对应 Java 按 URL 前缀推断 userType 后比对
                if user.user_type != user_type::ADMIN {
                    return Error::service(global::FORBIDDEN).into_response();
                }
                user.visit_tenant_id = None;
                request.extensions_mut().insert(user);
            }
            // 令牌无效时按匿名处理：免登录接口照常访问，受保护接口返回 401
            Err(Error::Service { .. }) => {}
            Err(error) => return error.into_response(),
        }
    }
    let user = request.extensions().get::<LoginUser>().cloned();
    request.extensions_mut().insert(security);
    let mut response = next.run(request).await;
    // 供外层的 API 日志读取登录用户；守卫里切换租户后会覆盖
    if let Some(user) = user
        && response.extensions().get::<LoginUser>().is_none()
    {
        response.extensions_mut().insert(user);
    }
    response
}

/// 路由的访问规则：是否免登录、是否忽略租户。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Access {
    /// Java `@PermitAll`。
    pub permit_all: bool,
    /// Java `@TenantIgnore`（或 `yudao.tenant.ignore-urls`）。
    pub tenant_ignore: bool,
}

impl Access {
    /// 需要登录、校验租户（默认）。
    pub const AUTHENTICATED: Self = Self {
        permit_all: false,
        tenant_ignore: false,
    };
    /// `@PermitAll`，仍校验租户（如登录接口）。
    pub const PERMIT_ALL: Self = Self {
        permit_all: true,
        tenant_ignore: false,
    };
    /// `@PermitAll` + `@TenantIgnore`。
    pub const PERMIT_ALL_TENANT_IGNORE: Self = Self {
        permit_all: true,
        tenant_ignore: true,
    };

    /// 给一组路由加上登录与租户校验。
    pub fn apply<S: Clone + Send + Sync + 'static>(self, router: Router<S>) -> Router<S> {
        router.route_layer(from_fn(move |request: Request, next: Next| {
            guard(self, request, next)
        }))
    }
}

const TENANT_FORBIDDEN: ErrorCode = ErrorCode::new(403, "您无权访问该租户的数据");
const TENANT_MISSING: ErrorCode = ErrorCode::new(400, "请求的租户标识未传递，请进行排查");

async fn guard(access: Access, mut request: Request, next: Next) -> Response {
    let user = request.extensions().get::<LoginUser>().cloned();
    if !access.permit_all && user.is_none() {
        return Error::service(global::UNAUTHORIZED).into_response();
    }
    let mut context = request
        .extensions()
        .get::<TenantContext>()
        .copied()
        .unwrap_or(TenantContext {
            tenant_id: None,
            ignore: false,
        });
    if let Some(user) = &user {
        match context.tenant_id {
            None => context.tenant_id = Some(user.tenant_id),
            Some(tenant_id) if tenant_id != user.tenant_id => {
                tracing::error!(
                    user_tenant = user.tenant_id,
                    user_id = user.id,
                    tenant_id,
                    path = %request.uri().path(),
                    "越权访问租户"
                );
                return Error::service(TENANT_FORBIDDEN).into_response();
            }
            Some(_) => {}
        }
    }
    if access.tenant_ignore {
        context.ignore = true;
    } else {
        let Some(tenant_id) = context.tenant_id else {
            tracing::error!(path = %request.uri().path(), "未传递租户编号");
            return Error::service(TENANT_MISSING).into_response();
        };
        let security = request.extensions().get::<Security>().cloned();
        if let Some(security) = security
            && let Err(error) = security.0.valid_tenant(tenant_id).await
        {
            return error.into_response();
        }
    }
    if let Some(user) = user
        && let Err(response) = visit_tenant(&mut request, &mut context, user).await
    {
        return response;
    }
    request.extensions_mut().insert(context);
    let user = request.extensions().get::<LoginUser>().cloned();
    let mut response = next.run(request).await;
    // 供外层的 API 日志读取租户与登录用户
    response.extensions_mut().insert(context);
    if let Some(user) = user {
        response.extensions_mut().insert(user);
    }
    response
}

/// 切换访问租户，对应 Java `TenantVisitContextInterceptor#preHandle`：
/// `visit-tenant-id` 与当前租户不同且路径不在排除列表时，需要 `system:tenant:visit` 权限（在用户自己的
/// 租户内判定）。切换后与 Java 一样跳过权限码校验（`skipPermissionCheck`，见 [`check_permissions`]）与数据权限。
///
/// 与 Java 的差异：Java 只校验请求头 `tenant-id` 的租户，不校验目标租户；这里切换前再校验目标租户存在、
/// 启用且未过期，不合法时按租户校验的业务错误返回（见 rust/DIFF.md）。
async fn visit_tenant(
    request: &mut Request,
    context: &mut TenantContext,
    mut user: LoginUser,
) -> Result<(), Response> {
    let Some(visit) = header_long(request.headers(), VISIT_TENANT_ID_HEADER) else {
        return Ok(());
    };
    if context.tenant_id == Some(visit) {
        return Ok(());
    }
    let path = request
        .extensions()
        .get::<RequestPath>()
        .map(|path| path.0.clone())
        .unwrap_or_else(|| request.uri().path().to_owned());
    if IGNORE_VISIT_PREFIXES
        .iter()
        .any(|prefix| path.starts_with(prefix))
    {
        return Ok(());
    }
    let Some(security) = request.extensions().get::<Security>().cloned() else {
        return Ok(());
    };
    match security
        .0
        .has_any_permissions(&user, context.tenant_id, &[VISIT_TENANT_PERMISSION])
        .await
    {
        Ok(true) => {}
        Ok(false) => return Err(Error::service(VISIT_FORBIDDEN).into_response()),
        Err(error) => return Err(error.into_response()),
    }
    if let Err(error) = security.0.valid_tenant(visit).await {
        return Err(error.into_response());
    }
    user.visit_tenant_id = Some(visit);
    context.tenant_id = Some(visit);
    request.extensions_mut().insert(user);
    Ok(())
}

/// 给单条路由加权限码，对应 `@PreAuthorize("@ss.hasPermission('...')")`。
pub fn permission<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
    code: &'static str,
) -> MethodRouter<S> {
    route.route_layer(from_fn(move |request: Request, next: Next| async move {
        check_permissions(&[code], request, next).await
    }))
}

/// 对应 `@PreAuthorize("@ss.hasAnyPermissions('a', 'b')")`。
pub fn any_permission<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
    codes: &'static [&'static str],
) -> MethodRouter<S> {
    route.route_layer(from_fn(move |request: Request, next: Next| async move {
        check_permissions(codes, request, next).await
    }))
}

async fn check_permissions(codes: &[&'static str], request: Request, next: Next) -> Response {
    let Some(user) = request.extensions().get::<LoginUser>().cloned() else {
        return Error::service(global::UNAUTHORIZED).into_response();
    };
    let security = request.extensions().get::<Security>().cloned();
    let tenant_id = request
        .extensions()
        .get::<TenantContext>()
        .and_then(|context| context.tenant_id);
    match authorize(
        &user,
        tenant_id,
        security.as_ref(),
        codes,
        request.uri().path(),
    )
    .await
    {
        Ok(()) => next.run(request).await,
        Err(error) => error.into_response(),
    }
}

/// 权限码判定，[`permission`] 与 [`Authorize`] 共用：没有安全后端按未登录处理；跨租户访问时已在
/// [`visit_tenant`] 校验过 `system:tenant:visit`，按 Java `skipPermissionCheck` 放行。
async fn authorize(
    user: &LoginUser,
    tenant_id: Option<i64>,
    security: Option<&Security>,
    codes: &[&str],
    path: &str,
) -> Result<()> {
    let Some(security) = security else {
        return Err(Error::service(global::UNAUTHORIZED));
    };
    if user
        .visit_tenant_id
        .is_some_and(|visit| visit != user.tenant_id)
    {
        return Ok(());
    }
    if security
        .0
        .has_any_permissions(user, tenant_id, codes)
        .await?
    {
        return Ok(());
    }
    tracing::warn!(user_id = user.id, path, "没有该操作权限");
    Err(Error::service(global::FORBIDDEN))
}

/// 在 handler 里、参数绑定与校验之后判定权限码，对应 Java `@PreAuthorize("@ss.hasPermission(...)")` 的实际顺序：
/// Spring MVC 先解析并校验方法参数（`@RequestParam` 缺失或类型错误、`@Valid` 失败都在这一步报 400），
/// 再由方法拦截器判权限（403）。登录与租户仍由 [`Access::apply`] 在路由之前校验（Java 的过滤器链）。
///
/// [`permission`] 路由层在参数绑定之前判定，无权限时先报 403；新接口按 Java 顺序时改用本提取器，
/// 在 handler 取完参数（请求体经 `ValidatedJson` 提取时已校验）之后调用 [`Authorize::has_permission`]。
#[derive(Clone)]
pub struct Authorize {
    user: LoginUser,
    tenant_id: Option<i64>,
    security: Option<Security>,
    path: String,
}

impl Authorize {
    /// 对应 `@ss.hasPermission('code')`：没有权限时返回 403。
    pub async fn has_permission(&self, code: &str) -> Result<()> {
        authorize(
            &self.user,
            self.tenant_id,
            self.security.as_ref(),
            &[code],
            &self.path,
        )
        .await
    }
}

impl<S: Send + Sync> FromRequestParts<S> for Authorize {
    type Rejection = Error;

    async fn from_request_parts(parts: &mut Parts, state: &S) -> Result<Self, Self::Rejection> {
        let user = LoginUser::from_request_parts(parts, state).await?;
        Ok(Self {
            user,
            tenant_id: parts
                .extensions
                .get::<TenantContext>()
                .and_then(|context| context.tenant_id),
            security: parts.extensions.get::<Security>().cloned(),
            path: parts.uri.path().to_owned(),
        })
    }
}

/// 未匹配的路由：未登录返回 401，已登录返回 404，对应 Java 先经 Spring Security 再到 `NoResourceFoundException`。
pub async fn fallback(request: Request) -> Response {
    if request.extensions().get::<LoginUser>().is_none() {
        return Error::service(global::UNAUTHORIZED).into_response();
    }
    let path = request.uri().path().trim_start_matches('/').to_owned();
    Error::Service {
        code: global::NOT_FOUND.code,
        msg: format!("请求地址不存在:{path}").into(),
    }
    .into_response()
}

/// 全局中间件层。
pub fn authenticate_layer<S: Clone + Send + Sync + 'static>(
    router: Router<S>,
    security: Security,
) -> Router<S> {
    router.layer(from_fn_with_state(security, authenticate))
}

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
