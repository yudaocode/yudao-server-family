//! 全局认证中间件：解析租户请求头与访问令牌，对应 Java `TokenAuthenticationFilter`、
//! `TenantContextWebFilter`；未匹配路由的兜底处理。

use axum::Router;
use axum::extract::{Request, State};
use axum::http::{HeaderMap, Uri};
use axum::middleware::{Next, from_fn_with_state};
use axum::response::{IntoResponse, Response};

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
