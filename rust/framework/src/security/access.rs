//! 路由访问规则与权限码判定，对应 Spring Security 的 permitAll 规则、`TenantSecurityWebFilter`、
//! `TenantVisitContextInterceptor` 和 `@PreAuthorize("@ss.hasPermission(...)")`。

use std::future::Future;
use std::pin::Pin;

use axum::Router;
use axum::extract::{FromRequest, FromRequestParts, MatchedPath, Request};
use axum::handler::Handler;
use axum::http::Method;
use axum::http::request::Parts;
use axum::middleware::{Next, from_fn};
use axum::response::{IntoResponse, Response};

use super::backend::Security;
use super::context::{
    LoginUser, RequestPath, TENANT_MISSING, TenantContext, VISIT_TENANT_ID_HEADER, header_long,
};
use crate::apilog::{HandlerResolved, ResultMeta};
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

/// 过滤器直接写出的拒绝：Spring Security 的 401、`TenantSecurityWebFilter` 的租户错误都不经过
/// `GlobalResponseBodyHandler`，Java 访问日志取不到 `CommonResult`，结果码记 0、提示为空。
pub(crate) fn filter_reject(error: Error) -> Response {
    let mut response = error.into_response();
    response.extensions_mut().remove::<ResultMeta>();
    response
}

/// 按路径放行、不限请求方法的地址，对应 infra `SecurityConfiguration` 的
/// `/admin-api/infra/file/*/get/**`（`@PermitAll` 则按映射的方法放行，GET 映射不放行 HEAD）。
pub(crate) fn is_path_permit(path: &str) -> bool {
    let Some(rest) = path.strip_prefix("/admin-api/infra/file/") else {
        return false;
    };
    let (config_id, rest) = rest.split_once('/').unwrap_or((rest, ""));
    !config_id.is_empty() && (rest == "get" || rest.starts_with("get/"))
}

/// 对应 Java `TenantSecurityWebFilter`（只处理 `/admin-api`、`/app-api`）：
/// - 登录用户的租户与请求头 `tenant-id` 不同时 403；请求头没有时取登录用户的租户；
/// - 不忽略租户时（`tenant_ignore` 按路径判断，不分方法），没有租户 400，租户不合法按业务错误。
///
/// 拒绝都按过滤器直接写出（[`filter_reject`]）。
pub(crate) async fn tenant_filter(
    request: &mut Request,
    user: Option<&LoginUser>,
    tenant_ignore: bool,
) -> Result<TenantContext, Response> {
    let mut context = request
        .extensions()
        .get::<TenantContext>()
        .copied()
        .unwrap_or(TenantContext {
            tenant_id: None,
            ignore: false,
        });
    if let Some(user) = user {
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
                return Err(filter_reject(Error::service(TENANT_FORBIDDEN)));
            }
            Some(_) => {}
        }
    }
    if tenant_ignore {
        context.ignore = true;
        return Ok(context);
    }
    let Some(tenant_id) = context.tenant_id else {
        tracing::error!(path = %request.uri().path(), "未传递租户编号");
        return Err(filter_reject(Error::service(TENANT_MISSING)));
    };
    let security = request.extensions().get::<Security>().cloned();
    if let Some(security) = security
        && let Err(error) = security.0.valid_tenant(tenant_id).await
    {
        return Err(filter_reject(error));
    }
    Ok(context)
}

async fn guard(access: Access, mut request: Request, next: Next) -> Response {
    let user = request.extensions().get::<LoginUser>().cloned();
    // HEAD 由 GET 处理器响应，但 `@PermitAll` 只放行映射的方法
    // nest 会去掉 /admin-api，路径放行规则按进入路由前的完整地址判断。
    let path = request
        .extensions()
        .get::<RequestPath>()
        .map_or_else(|| request.uri().path(), |original| original.0.as_str());
    let permit_all =
        access.permit_all && (request.method() != Method::HEAD || is_path_permit(path));
    if !permit_all && user.is_none() {
        return filter_reject(Error::service(global::UNAUTHORIZED));
    }
    let mut context = match tenant_filter(&mut request, user.as_ref(), access.tenant_ignore).await {
        Ok(context) => context,
        Err(response) => return response,
    };
    // 过了过滤器，DispatcherServlet 才找到处理器：访问日志从这里起有处理器的模块、操作名
    let resolved = request
        .extensions()
        .get::<MatchedPath>()
        .map(|matched| HandlerResolved(matched.as_str().into()));
    let filtered = context;
    if let Some(user) = user
        && let Err(mut response) = visit_tenant(&mut request, &mut context, user).await
    {
        // 拦截器拒绝时租户仍是过滤器设置的
        response.extensions_mut().insert(filtered);
        if let Some(resolved) = resolved {
            response.extensions_mut().insert(resolved);
        }
        return response;
    }
    request.extensions_mut().insert(context);
    let user = request.extensions().get::<LoginUser>().cloned();
    let mut response = next.run(request).await;
    // 供外层的 API 日志读取租户、登录用户与处理器
    response.extensions_mut().insert(context);
    if let Some(user) = user {
        response.extensions_mut().insert(user);
    }
    if let Some(resolved) = resolved {
        response.extensions_mut().insert(resolved);
    }
    response
}

/// 切换访问租户，对应 Java `TenantVisitContextInterceptor#preHandle`：
/// `visit-tenant-id` 与当前租户不同且路径不在排除列表时，需要 `system:tenant:visit` 权限（在用户自己的
/// 租户内判定）。切换后与 Java 一样跳过权限码校验（`skipPermissionCheck`，见 [`permission`]）与数据权限。
/// 租户状态只校验请求头 `tenant-id` 的租户（[`tenant_filter`]），不校验目标租户是否存在、启用或过期。
pub(crate) async fn visit_tenant(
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
    user.visit_tenant_id = Some(visit);
    context.tenant_id = Some(visit);
    request.extensions_mut().insert(user);
    Ok(())
}

/// 给 handler 加权限码，对应 `@PreAuthorize("@ss.hasPermission('...')")`，用法 `post(permission(create, "code"))`。
///
/// 判定顺序同 Spring MVC：未登录先报 401；再按 handler 的参数依次提取（`@RequestParam` 缺失或类型错误、
/// 请求体 `@Valid` 失败都在这一步报 400）；参数全部取到后才判权限码（403），最后执行 handler。
pub fn permission<H>(handler: H, code: &'static str) -> Guarded<H> {
    Guarded {
        handler,
        codes: Codes::One(code),
    }
}

/// 对应 `@PreAuthorize("@ss.hasAnyPermissions('a', 'b')")`，判定顺序同 [`permission`]。
pub fn any_permission<H>(handler: H, codes: &'static [&'static str]) -> Guarded<H> {
    Guarded {
        handler,
        codes: Codes::Any(codes),
    }
}

#[derive(Clone, Copy)]
enum Codes {
    One(&'static str),
    Any(&'static [&'static str]),
}

impl Codes {
    fn as_slice(&self) -> &[&'static str] {
        match self {
            Self::One(code) => std::slice::from_ref(code),
            Self::Any(codes) => codes,
        }
    }
}

/// 带权限码的 handler，见 [`permission`]。
#[derive(Clone)]
pub struct Guarded<H> {
    handler: H,
    codes: Codes,
}

/// 提取参数前取出的鉴权依据；参数提取可能消费请求，所以先取。
struct Pending {
    user: LoginUser,
    tenant_id: Option<i64>,
    security: Option<Security>,
    path: String,
}

impl Pending {
    fn take(parts: &Parts) -> Result<Self, Response> {
        let Some(user) = parts.extensions.get::<LoginUser>().cloned() else {
            return Err(Error::service(global::UNAUTHORIZED).into_response());
        };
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

    async fn check(self, codes: Codes) -> Result<(), Response> {
        authorize(
            &self.user,
            self.tenant_id,
            self.security.as_ref(),
            codes.as_slice(),
            &self.path,
        )
        .await
        .map_err(IntoResponse::into_response)
    }
}

impl<F, Fut, Res, S> Handler<((),), S> for Guarded<F>
where
    F: FnOnce() -> Fut + Clone + Send + Sync + 'static,
    Fut: Future<Output = Res> + Send,
    Res: IntoResponse,
    S: Send + Sync + 'static,
{
    type Future = Pin<Box<dyn Future<Output = Response> + Send>>;

    fn call(self, request: Request, _state: S) -> Self::Future {
        Box::pin(async move {
            let (parts, _body) = request.into_parts();
            let pending = match Pending::take(&parts) {
                Ok(pending) => pending,
                Err(response) => return response,
            };
            if let Err(response) = pending.check(self.codes).await {
                return response;
            }
            (self.handler)().await.into_response()
        })
    }
}

/// 与 axum 为普通函数实现 `Handler` 的方式相同：除最后一个参数外按 `FromRequestParts` 提取，最后一个按
/// `FromRequest` 提取（可以消费请求体）；全部成功后判权限码。
macro_rules! impl_guarded_handler {
    ([$($ty:ident),*], $last:ident) => {
        #[allow(non_snake_case, unused_mut)]
        impl<F, Fut, Res, S, M, $($ty,)* $last> Handler<(M, $($ty,)* $last,), S> for Guarded<F>
        where
            F: FnOnce($($ty,)* $last,) -> Fut + Clone + Send + Sync + 'static,
            Fut: Future<Output = Res> + Send,
            Res: IntoResponse,
            S: Send + Sync + 'static,
            $($ty: FromRequestParts<S> + Send,)*
            $last: FromRequest<S, M> + Send,
        {
            type Future = Pin<Box<dyn Future<Output = Response> + Send>>;

            fn call(self, request: Request, state: S) -> Self::Future {
                Box::pin(async move {
                    let (mut parts, body) = request.into_parts();
                    let pending = match Pending::take(&parts) {
                        Ok(pending) => pending,
                        Err(response) => return response,
                    };
                    $(
                        let $ty = match $ty::from_request_parts(&mut parts, &state).await {
                            Ok(value) => value,
                            Err(rejection) => return rejection.into_response(),
                        };
                    )*
                    let request = Request::from_parts(parts, body);
                    let $last = match $last::from_request(request, &state).await {
                        Ok(value) => value,
                        Err(rejection) => return rejection.into_response(),
                    };
                    if let Err(response) = pending.check(self.codes).await {
                        return response;
                    }
                    (self.handler)($($ty,)* $last,).await.into_response()
                })
            }
        }
    };
}

impl_guarded_handler!([], T1);
impl_guarded_handler!([T1], T2);
impl_guarded_handler!([T1, T2], T3);
impl_guarded_handler!([T1, T2, T3], T4);
impl_guarded_handler!([T1, T2, T3, T4], T5);
impl_guarded_handler!([T1, T2, T3, T4, T5], T6);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6], T7);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6, T7], T8);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6, T7, T8], T9);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6, T7, T8, T9], T10);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6, T7, T8, T9, T10], T11);
impl_guarded_handler!([T1, T2, T3, T4, T5, T6, T7, T8, T9, T10, T11], T12);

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
/// 一般接口用 [`permission`] 包装 handler 即可；本提取器用于 handler 内要按条件判不同权限码的场景，
/// 在取完参数（请求体经 `ValidatedJson` 提取时已校验）之后调用 [`Authorize::has_permission`]。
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

    /// 对应 `@ss.hasAnyPermissions('a', 'b')`：一个都没有时返回 403。
    pub async fn has_any_permission(&self, codes: &[&str]) -> Result<()> {
        authorize(
            &self.user,
            self.tenant_id,
            self.security.as_ref(),
            codes,
            &self.path,
        )
        .await
    }

    /// 审计字段 `creator`/`updater`：登录用户编号（同 [`Caller::operator`](super::Caller::operator)）。
    pub fn operator(&self) -> Option<String> {
        Some(self.user.id.to_string())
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

#[cfg(test)]
mod tests {
    use axum::Extension;
    use axum::body::Body;
    use axum::routing::post;
    use tower::ServiceExt;

    use super::*;
    use crate::security::backend::{BoxFuture, SecurityBackend};

    /// 固定判定结果的后端，只有租户 1、173 有效。
    struct Fixed(bool);

    impl SecurityBackend for Fixed {
        fn check_access_token<'a>(&'a self, _token: &'a str) -> BoxFuture<'a, Result<LoginUser>> {
            Box::pin(async { Err(Error::service(global::UNAUTHORIZED)) })
        }

        fn has_any_permissions<'a>(
            &'a self,
            _user: &'a LoginUser,
            _tenant_id: Option<i64>,
            _permissions: &'a [&'a str],
        ) -> BoxFuture<'a, Result<bool>> {
            let allowed = self.0;
            Box::pin(async move { Ok(allowed) })
        }

        fn valid_tenant(&self, tenant_id: i64) -> BoxFuture<'_, Result<()>> {
            Box::pin(async move {
                if matches!(tenant_id, 1 | 173) {
                    Ok(())
                } else {
                    Err(Error::internal("租户无效"))
                }
            })
        }
    }

    /// 模拟 `@RequestParam("ids") Long ids`：缺失或不是数字时报 400。
    struct Ids(i64);

    impl<S: Send + Sync> FromRequestParts<S> for Ids {
        type Rejection = Error;

        async fn from_request_parts(
            parts: &mut Parts,
            _state: &S,
        ) -> Result<Self, Self::Rejection> {
            parts
                .uri
                .query()
                .and_then(|query| query.strip_prefix("ids="))
                .and_then(|value| value.parse().ok())
                .map(Ids)
                .ok_or_else(|| Error::missing_param("ids"))
        }
    }

    fn user() -> LoginUser {
        LoginUser {
            id: 1,
            user_type: 2,
            tenant_id: 1,
            scopes: Vec::new(),
            expires_time: chrono::NaiveDateTime::default(),
            info: Vec::new(),
            visit_tenant_id: None,
        }
    }

    async fn call(allowed: bool, login: bool, uri: &str) -> serde_json::Value {
        let mut app = Router::new()
            .route(
                "/x",
                post(permission(
                    async |Ids(id): Ids| id.to_string(),
                    "demo:x:delete",
                )),
            )
            .layer(Extension(Security::new(Fixed(allowed))));
        if login {
            app = app.layer(Extension(user()));
        }
        let response = app
            .oneshot(Request::post(uri).body(Body::empty()).unwrap())
            .await
            .unwrap();
        let body = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        serde_json::from_slice(&body).unwrap_or_else(|_| {
            serde_json::Value::String(String::from_utf8_lossy(&body).into_owned())
        })
    }

    /// Spring MVC 顺序：未登录 401 → 参数绑定 400 → 权限 403 → 执行。
    #[tokio::test]
    async fn binds_parameters_before_checking_permission() {
        assert_eq!(call(false, true, "/x").await["code"], 400);
        assert_eq!(call(false, true, "/x?ids=a").await["code"], 400);
        assert_eq!(call(false, true, "/x?ids=7").await["code"], 403);
        assert_eq!(call(false, false, "/x").await["code"], 401);
        // 有权限时执行 handler，响应体是它返回的 "7"（按 JSON 读成数字）
        assert_eq!(call(true, true, "/x?ids=7").await, serde_json::json!(7));
    }

    /// 切换租户只看 `system:tenant:visit`，不校验目标租户；切换前的租户照常校验。
    #[tokio::test]
    async fn visit_checks_permission_but_not_target_tenant() {
        let send = async |allowed: bool, tenant: i64, visit: &str| {
            let app = Access::AUTHENTICATED
                .apply(Router::new().route(
                    "/x",
                    axum::routing::get(async |request: Request| {
                        let context = request.extensions().get::<TenantContext>().unwrap();
                        let user = request.extensions().get::<LoginUser>().unwrap();
                        format!("{:?} {:?}", context.tenant_id, user.visit_tenant_id)
                    }),
                ))
                .layer(Extension(Security::new(Fixed(allowed))))
                .layer(Extension(LoginUser {
                    tenant_id: tenant,
                    ..user()
                }));
            let request = Request::get("/x")
                .header(VISIT_TENANT_ID_HEADER, visit)
                .body(Body::empty())
                .unwrap();
            let response = app.oneshot(request).await.unwrap();
            let body = axum::body::to_bytes(response.into_body(), 1024)
                .await
                .unwrap();
            String::from_utf8(body.to_vec()).unwrap()
        };
        // 目标租户 9 无效，仍然切换
        assert_eq!(send(true, 1, "9").await, "Some(9) Some(9)");
        assert_eq!(send(true, 1, "1").await, "Some(1) None");
        assert!(send(false, 1, "9").await.contains("您无权切换租户"));
        assert!(send(true, 9, "1").await.contains("500"), "原租户无效");
    }

    #[test]
    fn path_permit_matches_file_download_only() {
        for path in [
            "/admin-api/infra/file/4/get",
            "/admin-api/infra/file/4/get/",
            "/admin-api/infra/file/4/get/a/b.png",
        ] {
            assert!(is_path_permit(path), "{path}");
        }
        for path in [
            "/admin-api/infra/file/page",
            "/admin-api/infra/file//get/a",
            "/admin-api/infra/file/4/getx",
            "/admin-api/infra/file/4/5/get",
            "/app-api/infra/file/4/get/a",
        ] {
            assert!(!is_path_permit(path), "{path}");
        }
    }

    /// `@PermitAll` 的 GET 不放行匿名 HEAD（过滤器 401，访问日志没有结果与处理器）；按路径放行的下载放行 HEAD；
    /// 通过过滤器后响应带处理器标记。
    #[tokio::test]
    async fn head_needs_login_unless_path_permit() {
        let app = Router::new().nest(
            "/admin-api",
            Access::PERMIT_ALL_TENANT_IGNORE.apply(
                Router::new()
                    .route("/open", axum::routing::get(async || "ok"))
                    .route(
                        "/infra/file/{id}/get/{*path}",
                        axum::routing::get(async || "file"),
                    ),
            ),
        );
        let app = crate::security::authenticate_layer(app, Security::new(Fixed(true)));
        let send = |method: Method, uri: &'static str| {
            let app = app.clone();
            async move {
                app.oneshot(
                    Request::builder()
                        .method(method)
                        .uri(uri)
                        .header("tenant-id", "173")
                        .body(Body::empty())
                        .unwrap(),
                )
                .await
                .unwrap()
            }
        };
        let rejected = send(Method::HEAD, "/admin-api/open").await;
        assert_eq!(
            rejected
                .extensions()
                .get::<TenantContext>()
                .unwrap()
                .tenant_id,
            Some(173)
        );
        assert!(rejected.extensions().get::<ResultMeta>().is_none());
        assert!(rejected.extensions().get::<HandlerResolved>().is_none());
        // Axum 在路由返回时清空 HEAD 响应体，业务码在路由清空之前验证。
        assert!(
            axum::body::to_bytes(rejected.into_body(), 1024)
                .await
                .unwrap()
                .is_empty()
        );
        use tower::Layer;
        let service = from_fn(|request: Request, next: Next| {
            guard(Access::PERMIT_ALL_TENANT_IGNORE, request, next)
        })
        .layer(tower::service_fn(|_: Request| async {
            Ok::<_, std::convert::Infallible>("unexpected")
        }));
        let response = service
            .oneshot(
                Request::builder()
                    .method(Method::HEAD)
                    .uri("/admin-api/open")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        let body = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&body).unwrap()["code"],
            401
        );
        let open = send(Method::GET, "/admin-api/open").await;
        assert_eq!(
            open.extensions()
                .get::<HandlerResolved>()
                .map(|resolved| resolved.0.to_string()),
            Some("/admin-api/open".to_owned())
        );
        let file = send(Method::HEAD, "/admin-api/infra/file/4/get/a.png").await;
        assert_eq!(
            file.extensions()
                .get::<HandlerResolved>()
                .map(|resolved| resolved.0.to_string()),
            Some("/admin-api/infra/file/{id}/get/{*path}".to_owned())
        );
    }
}
