use axum::Router;
use axum::extract::State;
use axum::http::{HeaderMap, Uri};
use axum::routing::{get, post};
use yudao_framework::Result;
use yudao_framework::security::{Access, LoginUser, TenantContext, bearer_token};
use yudao_framework::web::{ClientInfo, CommonResult, ServletParams, ValidatedJson};

use super::dto::{AuthLoginReqVo, AuthLoginRespVo, AuthPermissionInfoRespVo};
use super::service::AuthService;
use crate::Ctx;

/// Java `AuthController`：类上没有 `@TenantIgnore`，免登录接口也要求租户。
pub(crate) fn admin_router() -> Router<Ctx> {
    let permit_all = Access::PERMIT_ALL.apply(
        Router::new()
            .route("/system/auth/login", post(login))
            .route("/system/auth/logout", post(logout))
            .route("/system/auth/refresh-token", post(refresh_token)),
    );
    let authenticated = Access::AUTHENTICATED
        .apply(Router::new().route("/system/auth/get-permission-info", get(get_permission_info)));
    permit_all.merge(authenticated)
}

/// 使用账号密码登录。Java：`AuthController#login`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/login",
    tag = "管理后台 - 认证",
    summary = "使用账号密码登录",
    request_body = AuthLoginReqVo,
    responses((status = 200, description = "CommonResult<AuthLoginRespVO>"))
)]
async fn login(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    ValidatedJson(request): ValidatedJson<AuthLoginReqVo>,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .login(request)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 登出系统。令牌不存在也返回 `true`。Java：`AuthController#logout`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/logout",
    tag = "管理后台 - 认证",
    summary = "登出系统",
    responses((status = 200, description = "CommonResult<Boolean>"))
)]
async fn logout(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    headers: HeaderMap,
    uri: Uri,
) -> Result<CommonResult<bool>> {
    if let Some(token) = bearer_token(&headers, &uri).filter(|token| !token.trim().is_empty()) {
        let tenant = tenant.scope()?;
        AuthService::new(&ctx, tenant, &client)
            .logout(&token)
            .await?;
    }
    Ok(CommonResult::success(Some(true)))
}

/// 刷新令牌。`refreshToken` 可放查询串或表单。Java：`AuthController#refreshToken`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/refresh-token",
    tag = "管理后台 - 认证",
    summary = "刷新令牌",
    params(("refreshToken" = String, Query, description = "刷新令牌")),
    responses((status = 200, description = "CommonResult<AuthLoginRespVO>"))
)]
async fn refresh_token(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let refresh_token = params.required("refreshToken")?;
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .refresh_token(&refresh_token)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 获取登录用户的权限信息。用户不存在时 `data` 为 `null`。Java：`AuthController#getPermissionInfo`。
#[utoipa::path(
    get,
    path = "/admin-api/system/auth/get-permission-info",
    tag = "管理后台 - 认证",
    summary = "获取登录用户的权限信息",
    responses((status = 200, description = "CommonResult<AuthPermissionInfoRespVO>"))
)]
async fn get_permission_info(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: LoginUser,
) -> Result<CommonResult<AuthPermissionInfoRespVo>> {
    let tenant = tenant.scope()?;
    let info = AuthService::new(&ctx, tenant, &client)
        .permission_info(user.id)
        .await?;
    Ok(CommonResult::success(info))
}

#[cfg(test)]
mod tests {
    use utoipa::OpenApi;

    #[derive(OpenApi)]
    #[openapi(paths(
        super::login,
        super::logout,
        super::refresh_token,
        super::get_permission_info
    ))]
    struct ApiDoc;

    #[test]
    fn openapi_matches_java_mapping() {
        let openapi = serde_json::to_value(ApiDoc::openapi()).unwrap();
        for (path, method) in [
            ("/admin-api/system/auth/login", "post"),
            ("/admin-api/system/auth/logout", "post"),
            ("/admin-api/system/auth/refresh-token", "post"),
            ("/admin-api/system/auth/get-permission-info", "get"),
        ] {
            let item = openapi["paths"][path].as_object().unwrap();
            let methods: Vec<_> = item.keys().collect();
            assert_eq!(methods, [method], "{path}");
        }
        let params =
            &openapi["paths"]["/admin-api/system/auth/refresh-token"]["post"]["parameters"];
        assert_eq!(params[0]["name"], "refreshToken");
        assert_eq!(params[0]["required"], true);
    }
}
