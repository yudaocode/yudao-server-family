//! 路由访问规则与权限码判定，对应 Spring Security 的 permitAll 规则、`TenantSecurityWebFilter`、
//! `TenantVisitContextInterceptor` 和 `@PreAuthorize("@ss.hasPermission(...)")`。

use axum::Router;
use axum::extract::{FromRequestParts, Request};
use axum::http::request::Parts;
use axum::middleware::{Next, from_fn};
use axum::response::{IntoResponse, Response};
use axum::routing::MethodRouter;

use super::backend::Security;
use super::context::{
    LoginUser, RequestPath, TENANT_MISSING, TenantContext, VISIT_TENANT_ID_HEADER, header_long,
};
use crate::common::exception::{Error, ErrorCode, Result, global};

/// 切换租户需要的权限，对应 Java `TenantVisitContextInterceptor`。
const VISIT_TENANT_PERMISSION: &str = "system:tenant:visit";

/// 不处理 `visit-tenant-id` 的路径前缀，对应 `yudao.tenant.ignore-visit-urls`。
const IGNORE_VISIT_PREFIXES: [&str; 2] =
    ["/admin-api/system/user/profile/", "/admin-api/system/auth/"];

const VISIT_FORBIDDEN: ErrorCode = ErrorCode::new(403, "您无权切换租户");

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
