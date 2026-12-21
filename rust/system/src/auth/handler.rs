use axum::Router;
use axum::extract::State;
use axum::routing::{get, post};
use yudao_framework::Result;
use yudao_framework::apilog::with_sanitize_keys;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::security::{Access, LoginUser, RequestToken, TenantContext};
use yudao_framework::web::{ClientInfo, RequestParams, ServletParams, ValidatedJson};

use super::dto::{
    AuthLoginReqVo, AuthLoginRespVo, AuthPermissionInfoRespVo, AuthQrcodeConfirmReqVo,
    AuthQrcodeCreateRespVo, AuthQrcodePollReqVo, AuthQrcodePollRespVo, AuthRegisterReqVo,
    AuthResetPasswordReqVo, AuthSmsLoginReqVo, AuthSmsSendReqVo, AuthSocialLoginReqVo,
};
use super::service::AuthService;
use crate::Ctx;
use crate::enums::login_log_type;

/// 认证接口的访问、错误日志另外删除的字段：短信验证码、社交授权码与 state（Java 原样记录），以及扫码登录的
/// 领取凭证 `secret`（Java 对两个扫码接口用 `@ApiAccessLog(requestEnable = false)` 整体不记请求）。
const AUTH_LOG_SANITIZE_KEYS: &[&str] = &["code", "socialCode", "state", "socialState", "secret"];

/// Java `AuthController`：类上没有 `@TenantIgnore`，免登录接口也要求租户。
pub(crate) fn admin_router() -> Router<Ctx> {
    let permit_all = Access::PERMIT_ALL.apply(
        Router::new()
            .route("/system/auth/login", post(login))
            .route("/system/auth/logout", post(logout))
            .route("/system/auth/refresh-token", post(refresh_token))
            .route("/system/auth/sms-login", post(sms_login))
            .route("/system/auth/send-sms-code", post(send_sms_code))
            .route("/system/auth/reset-password", post(reset_password))
            .route(
                "/system/auth/social-auth-redirect",
                get(social_auth_redirect),
            )
            .route("/system/auth/social-login", post(social_login))
            .route("/system/auth/register", post(register))
            .route("/system/auth/create-qrcode", post(create_qrcode))
            .route("/system/auth/qrcode-login", post(qrcode_login)),
    );
    let permit_all = with_sanitize_keys(permit_all, AUTH_LOG_SANITIZE_KEYS);
    let authenticated = Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/auth/get-permission-info", get(get_permission_info))
            .route("/system/auth/confirm-qrcode", post(confirm_qrcode)),
    );
    permit_all.merge(authenticated)
}

/// 使用账号密码登录。Java：`AuthController#login`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/login",
    tag = "管理后台 - 认证",
    summary = "使用账号密码登录",
    request_body = AuthLoginReqVo,
    responses((status = 200, body = CommonResult<AuthLoginRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn login(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ValidatedJson(request): ValidatedJson<AuthLoginReqVo>,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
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
    responses((status = 200, body = CommonResult<bool>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn logout(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    token: Option<axum::Extension<RequestToken>>,
) -> Result<CommonResult<bool>> {
    if let Some(axum::Extension(RequestToken(token))) = token {
        let tenant = tenant.scope()?;
        // 令牌有效时认证层已带上登录用户（即本人），作为登出日志的创建人与令牌行的删除人
        AuthService::new(&ctx, tenant, &client)
            .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
            .logout(&token, login_log_type::LOGOUT_SELF)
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
    params(("refreshToken" = String, Query, description = "刷新令牌"), ("tenant-id" = i64, Header, description = "租户编号")),
    responses((status = 200, body = CommonResult<AuthLoginRespVo>)),
    security(())
)]
async fn refresh_token(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let refresh_token = params.required("refreshToken")?;
    let tenant = tenant.scope()?;
    // 免登录接口：请求带有效访问令牌时认证层仍解析出登录用户（Java TokenAuthenticationFilter），
    // 过期分支的 deleteById 以它填充 updater
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
        .refresh_token(&refresh_token)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 使用短信验证码登录。Java：`AuthController#smsLogin`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/sms-login",
    tag = "管理后台 - 认证",
    summary = "使用短信验证码登录",
    request_body = AuthSmsLoginReqVo,
    responses((status = 200, body = CommonResult<AuthLoginRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn sms_login(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ValidatedJson(request): ValidatedJson<AuthSmsLoginReqVo>,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
        .sms_login(request)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 发送手机验证码。Java：`AuthController#sendLoginSmsCode`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/send-sms-code",
    tag = "管理后台 - 认证",
    summary = "发送手机验证码",
    request_body = AuthSmsSendReqVo,
    responses((status = 200, body = CommonResult<bool>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn send_sms_code(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    ValidatedJson(request): ValidatedJson<AuthSmsSendReqVo>,
) -> Result<CommonResult<bool>> {
    let tenant = tenant.scope()?;
    AuthService::new(&ctx, tenant, &client)
        .send_sms_code(request)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

/// 重置密码。Java：`AuthController#resetPassword`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/reset-password",
    tag = "管理后台 - 认证",
    summary = "重置密码",
    request_body = AuthResetPasswordReqVo,
    responses((status = 200, body = CommonResult<bool>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn reset_password(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    ValidatedJson(request): ValidatedJson<AuthResetPasswordReqVo>,
) -> Result<CommonResult<bool>> {
    let tenant = tenant.scope()?;
    AuthService::new(&ctx, tenant, &client)
        .reset_password(request)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

/// 社交授权的跳转地址。`type`、`redirectUri` 都必填（`@RequestParam`）。Java：`AuthController#socialLogin`，
/// `@PermitAll`。
#[utoipa::path(
    get,
    path = "/admin-api/system/auth/social-auth-redirect",
    tag = "管理后台 - 认证",
    summary = "社交授权的跳转",
    params(
        ("tenant-id" = i64, Header, description = "租户编号"),
        ("type" = i32, Query, description = "社交类型"),
        ("redirectUri" = String, Query, description = "回调路径")
    ),
    responses((status = 200, body = CommonResult<String>)),
    security(())
)]
async fn social_auth_redirect(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    params: RequestParams,
) -> Result<CommonResult<String>> {
    // `Integer` 溢出时 Java 报参数类型错误；这里按未知平台处理（「社交平台未开启」）
    let social_type = i32::try_from(params.required_long("type")?).unwrap_or(i32::MIN);
    let redirect_uri = params.required("redirectUri")?;
    let tenant = tenant.scope()?;
    let url = AuthService::new(&ctx, tenant, &client)
        .social_authorize_url(social_type, redirect_uri)
        .await?;
    Ok(CommonResult::success(Some(url)))
}

/// 社交快捷登录，使用 code 授权码。Java：`AuthController#socialQuickLogin`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/social-login",
    tag = "管理后台 - 认证",
    summary = "社交快捷登录，使用 code 授权码",
    request_body = AuthSocialLoginReqVo,
    responses((status = 200, body = CommonResult<AuthLoginRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn social_login(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ValidatedJson(request): ValidatedJson<AuthSocialLoginReqVo>,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
        .social_login(request)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 注册用户。Java：`AuthController#register`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/register",
    tag = "管理后台 - 认证",
    summary = "注册用户",
    request_body = AuthRegisterReqVo,
    responses((status = 200, body = CommonResult<AuthLoginRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn register(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ValidatedJson(request): ValidatedJson<AuthRegisterReqVo>,
) -> Result<CommonResult<AuthLoginRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
        .register(request)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 生成扫码登录二维码。Java：`AuthController#createAuthQrcode`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/create-qrcode",
    tag = "管理后台 - 认证",
    summary = "生成扫码登录二维码",
    responses((status = 200, body = CommonResult<AuthQrcodeCreateRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn create_qrcode(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
) -> Result<CommonResult<AuthQrcodeCreateRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .create_auth_qrcode()
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 手机确认扫码登录，要求登录。Java：`AuthController#confirmAuthQrcode`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/confirm-qrcode",
    tag = "管理后台 - 认证",
    summary = "手机确认扫码登录",
    request_body = AuthQrcodeConfirmReqVo,
    responses((status = 200, body = CommonResult<bool>))
)]
async fn confirm_qrcode(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: LoginUser,
    ValidatedJson(request): ValidatedJson<AuthQrcodeConfirmReqVo>,
) -> Result<CommonResult<bool>> {
    let tenant = tenant.scope()?;
    AuthService::new(&ctx, tenant, &client)
        .confirm_auth_qrcode(request.qrcode_id.as_deref().unwrap_or_default(), user.id)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

/// 电脑轮询领取扫码登录结果。Java：`AuthController#qrcodeLogin`，`@PermitAll`。
#[utoipa::path(
    post,
    path = "/admin-api/system/auth/qrcode-login",
    tag = "管理后台 - 认证",
    summary = "电脑轮询领取扫码登录结果",
    request_body = AuthQrcodePollReqVo,
    responses((status = 200, body = CommonResult<AuthQrcodePollRespVo>)),
    security(()),
    params(("tenant-id" = i64, Header, description = "租户编号"))
)]
async fn qrcode_login(
    State(ctx): State<Ctx>,
    tenant: TenantContext,
    client: ClientInfo,
    user: Option<axum::Extension<LoginUser>>,
    ValidatedJson(request): ValidatedJson<AuthQrcodePollReqVo>,
) -> Result<CommonResult<AuthQrcodePollRespVo>> {
    let tenant = tenant.scope()?;
    let response = AuthService::new(&ctx, tenant, &client)
        .with_operator(user.map(|axum::Extension(user)| user.id.to_string()))
        .qrcode_login(request)
        .await?;
    Ok(CommonResult::success(Some(response)))
}

/// 获取登录用户的权限信息。用户不存在时 `data` 为 `null`。Java：`AuthController#getPermissionInfo`。
#[utoipa::path(
    get,
    path = "/admin-api/system/auth/get-permission-info",
    tag = "管理后台 - 认证",
    summary = "获取登录用户的权限信息",
    responses((status = 200, body = CommonResult<AuthPermissionInfoRespVo>))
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
        super::sms_login,
        super::send_sms_code,
        super::reset_password,
        super::social_auth_redirect,
        super::social_login,
        super::register,
        super::create_qrcode,
        super::confirm_qrcode,
        super::qrcode_login,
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
            ("/admin-api/system/auth/sms-login", "post"),
            ("/admin-api/system/auth/send-sms-code", "post"),
            ("/admin-api/system/auth/reset-password", "post"),
            ("/admin-api/system/auth/social-auth-redirect", "get"),
            ("/admin-api/system/auth/social-login", "post"),
            ("/admin-api/system/auth/register", "post"),
            ("/admin-api/system/auth/create-qrcode", "post"),
            ("/admin-api/system/auth/confirm-qrcode", "post"),
            ("/admin-api/system/auth/qrcode-login", "post"),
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
