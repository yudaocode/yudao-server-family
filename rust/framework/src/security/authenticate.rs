//! 全局认证中间件：解析租户请求头与访问令牌，对应 Java `TokenAuthenticationFilter`、
//! `TenantContextWebFilter`；未匹配路由的兜底处理。

use axum::Router;
use axum::extract::{Request, State};
use axum::http::{HeaderMap, Uri};
use axum::middleware::{Next, from_fn_with_state};
use axum::response::{IntoResponse, Response};

use super::access::{filter_reject, is_path_permit, tenant_filter, visit_tenant};
use super::backend::Security;
use super::context::{
    LoginUser, RequestPath, TENANT_ID_HEADER, TOKEN_HEADER, TOKEN_PARAMETER, TenantContext,
    header_long,
};
use crate::common::enums::user_type;
use crate::common::exception::{Error, global};

/// 取访问令牌，对应 Java `SecurityFrameworkUtils#obtainAuthorization`：
/// 先读请求头 `Authorization`，为空再读参数 `token`；没有可见字符时为 `None`；
/// 含 `Bearer ` 时取其后的部分并去掉首尾空白，否则原样返回。
pub fn bearer_token(headers: &HeaderMap, uri: &Uri) -> Option<String> {
    token_value(headers, uri).and_then(normalize_token)
}

fn token_value(headers: &HeaderMap, uri: &Uri) -> Option<String> {
    headers
        .get(TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .filter(|value| !value.is_empty())
        .map(ToOwned::to_owned)
        .or_else(|| {
            form_urlencoded::parse(uri.query().unwrap_or_default().as_bytes())
                .find(|(key, _)| key == TOKEN_PARAMETER)
                .map(|(_, value)| value.into_owned())
        })
}

fn normalize_token(raw: String) -> Option<String> {
    if raw.trim().is_empty() {
        return None;
    }
    let token = match raw.find("Bearer ") {
        Some(index) => raw[index + 7..].trim().to_owned(),
        None => raw,
    };
    Some(token)
}

/// 请求唯一的令牌来源。登出处理器与认证过滤器复用同一值，不记录凭据。
#[derive(Clone)]
pub struct RequestToken(pub String);

/// 全局中间件：解析租户请求头与访问令牌，写入请求扩展。
pub async fn authenticate(
    State(security): State<Security>,
    mut request: Request,
    next: Next,
) -> Response {
    let path = request.uri().path().to_owned();
    request.extensions_mut().insert(RequestPath(path));
    let header_tenant = header_long(request.headers(), TENANT_ID_HEADER);
    let context = TenantContext {
        tenant_id: header_tenant,
        ignore: false,
    };
    request.extensions_mut().insert(context);
    let raw = match token_value(request.headers(), request.uri()) {
        None if request.method() == axum::http::Method::POST => {
            match crate::web::form_parameter(&mut request, TOKEN_PARAMETER).await {
                Ok(value) => value,
                Err(error) => return error.into_response(),
            }
        }
        value => value,
    };
    if let Some(token) = raw.and_then(normalize_token) {
        match security.0.check_access_token(&token).await {
            Ok(mut user) => {
                // Mini 版只支持管理员令牌；App 接口要求会员类型，管理员令牌在租户校验前拒绝。
                if user.user_type != user_type::ADMIN
                    || request.uri().path().starts_with("/app-api")
                {
                    return Error::service(global::FORBIDDEN).into_response();
                }
                user.visit_tenant_id = None;
                request.extensions_mut().insert(user);
            }
            // 令牌无效时按匿名处理：免登录接口照常访问，受保护接口返回 401
            Err(Error::Service { .. }) => {}
            Err(error) => return error.into_response(),
        }
        request.extensions_mut().insert(RequestToken(token));
    }
    let user = request.extensions().get::<LoginUser>().cloned();
    request.extensions_mut().insert(security);
    let mut response = next.run(request).await;
    // 过滤器直接返回 401 时尚未进入租户守卫，访问日志仍应记录请求头里的租户。
    if response.extensions().get::<TenantContext>().is_none() {
        response.extensions_mut().insert(context);
    }
    // 供外层的 API 日志读取登录用户；守卫里切换租户后会覆盖
    if let Some(user) = user
        && response.extensions().get::<LoginUser>().is_none()
    {
        response.extensions_mut().insert(user);
    }
    response
}

/// `/admin-api`、`/app-api` 开头的请求，对应 Java `ApiRequestFilter` 的范围（`TenantSecurityWebFilter` 只处理它们）。
fn is_api_path(path: &str) -> bool {
    path.starts_with("/admin-api") || path.starts_with("/app-api")
}

/// 未匹配的路由，对应 Java 先经 Spring Security，再由 Spring 默认的 `/**` 静态资源映射处理、报
/// `NoResourceFoundException`：
/// - 未登录返回 401；
/// - `/admin-api`、`/app-api` 下先过 `TenantSecurityWebFilter`（越权 403、缺租户、租户禁用或过期按业务错误；
///   `@TenantIgnore` 的路径不校验租户），其它路径不经过它；
/// - 所有路径都过 `TenantVisitContextInterceptor`（全局注册，静态资源映射同样挂着它），切换租户无权限时 403；
/// - 最后返回 404，资源路径去掉首尾的 `/`（Java 实跑：带尾斜杠的地址报错时不带尾斜杠）。
pub async fn fallback(mut request: Request) -> Response {
    let Some(user) = request.extensions().get::<LoginUser>().cloned() else {
        return filter_reject(Error::service(global::UNAUTHORIZED));
    };
    let path = request.uri().path().to_owned();
    let mut context = request
        .extensions()
        .get::<TenantContext>()
        .copied()
        .unwrap_or(TenantContext {
            tenant_id: None,
            ignore: false,
        });
    if is_api_path(&path) {
        let tenant_ignore = crate::apilog::routes::is_tenant_ignore_path(&path);
        match tenant_filter(&mut request, Some(&user), tenant_ignore).await {
            Ok(filtered) => context = filtered,
            Err(response) => return response,
        }
    }
    // 访问日志在拦截器换回之后写入，记切换前的租户
    let logged = context;
    let mut response = match visit_tenant(&mut request, &mut context, user).await {
        Err(response) => response,
        Ok(()) => Error::Service {
            code: global::NOT_FOUND.code,
            msg: format!("请求地址不存在:{}", path.trim_matches('/')).into(),
        }
        .into_response(),
    };
    response.extensions_mut().insert(logged);
    response
}

/// 路由存在、方法不匹配，对应 Java 查找处理器时抛出 `HttpRequestMethodNotSupportedException`：
/// - 未登录返回 401（`@PermitAll` 按映射的方法放行，不放行别的方法；按路径放行的文件下载不限方法）；
/// - `/admin-api`、`/app-api` 下先过 `TenantSecurityWebFilter`（是否忽略租户按路径判断，不分方法）；
/// - 不经过拦截器，不校验切换租户；最后返回 405「请求方法不正确」。
pub async fn method_not_allowed(mut request: Request) -> Response {
    let path = request.uri().path().to_owned();
    let user = request.extensions().get::<LoginUser>().cloned();
    if user.is_none() && !is_path_permit(&path) {
        return filter_reject(Error::service(global::UNAUTHORIZED));
    }
    let mut context = request.extensions().get::<TenantContext>().copied();
    if is_api_path(&path) {
        let tenant_ignore = crate::apilog::routes::is_tenant_ignore_path(&path);
        match tenant_filter(&mut request, user.as_ref(), tenant_ignore).await {
            Ok(filtered) => context = Some(filtered),
            Err(response) => return response,
        }
    }
    let mut response = Error::Service {
        code: global::METHOD_NOT_ALLOWED.code,
        msg: format!(
            "请求方法不正确:Request method '{}' is not supported",
            request.method()
        )
        .into(),
    }
    .into_response();
    if let Some(context) = context {
        response.extensions_mut().insert(context);
    }
    response
}

/// 全局中间件层。
pub fn authenticate_layer<S: Clone + Send + Sync + 'static>(
    router: Router<S>,
    security: Security,
) -> Router<S> {
    router.layer(from_fn_with_state(security, authenticate))
}
