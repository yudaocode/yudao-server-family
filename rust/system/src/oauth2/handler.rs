use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::{Access, Authorize, Caller};
use yudao_framework::web::{ClientInfo, RequestParams, ServletParams, ValidatedJson};

use super::dto::{OAuth2AccessTokenRespVo, OAuth2ClientRespVo, OAuth2ClientSaveReqVo};
use super::{client, token};
use crate::Ctx;
use crate::auth::AuthService;
use crate::enums::login_log_type;

/// Java `OAuth2ClientController`、`OAuth2TokenController`（管理端）。OAuth2 开放接口（`/system/oauth2/*`）不在首版。
///
/// 处理顺序按 Java：登录与租户由 [`Access`] 在路由前校验（过滤器链）；参数先绑定、校验（缺参、类型错误、
/// `@Valid` 失败报 400），再判权限码（`@PreAuthorize` 方法拦截器，403），所以权限码在各 handler 取完参数后
/// 经 [`Authorize::has_permission`] 判定。四个删除接口的参数取查询串与 `application/x-www-form-urlencoded`
/// 请求体（[`ServletParams`]，Spring `FormContentFilter` 给 DELETE 合并表单，查询串的值在前）。
///
/// 批量强制退出的 `accessTokens` 由访问日志入口的内置脱敏字段删除（`yudao_framework::apilog`），
/// 认证层提前拒绝的请求同样不记令牌。
pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/oauth2-client/create", post(create_oauth2_client))
            .route("/system/oauth2-client/update", put(update_oauth2_client))
            .route("/system/oauth2-client/delete", delete(delete_oauth2_client))
            .route(
                "/system/oauth2-client/delete-list",
                delete(delete_oauth2_client_list),
            )
            .route("/system/oauth2-client/get", get(get_oauth2_client))
            .route("/system/oauth2-client/page", get(get_oauth2_client_page))
            .route("/system/oauth2-token/page", get(get_access_token_page))
            .route("/system/oauth2-token/delete", delete(delete_access_token))
            .route(
                "/system/oauth2-token/delete-list",
                delete(delete_access_token_list),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/oauth2-client/create", tag = "管理后台 - OAuth2.0 客户端", summary = "创建 OAuth2 客户端", request_body = OAuth2ClientSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_oauth2_client(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    ValidatedJson(req): ValidatedJson<OAuth2ClientSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    auth.has_permission("system:oauth2-client:create").await?;
    let id = client::create_oauth2_client(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/oauth2-client/update", tag = "管理后台 - OAuth2.0 客户端", summary = "更新 OAuth2 客户端", request_body = OAuth2ClientSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_oauth2_client(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    ValidatedJson(req): ValidatedJson<OAuth2ClientSaveReqVo>,
) -> Result<CommonResult<bool>> {
    auth.has_permission("system:oauth2-client:update").await?;
    client::update_oauth2_client(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/oauth2-client/delete", tag = "管理后台 - OAuth2.0 客户端", summary = "删除 OAuth2 客户端", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_oauth2_client(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:oauth2-client:delete").await?;
    client::delete_oauth2_client(&ctx.db, caller.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/oauth2-client/delete-list", tag = "管理后台 - OAuth2.0 客户端", summary = "批量删除 OAuth2 客户端", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_oauth2_client_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:oauth2-client:delete").await?;
    client::delete_oauth2_client_list(&ctx.db, caller.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/oauth2-client/get", tag = "管理后台 - OAuth2.0 客户端", summary = "获得 OAuth2 客户端", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<OAuth2ClientRespVo>)))]
async fn get_oauth2_client(
    State(ctx): State<Ctx>,
    auth: Authorize,
    params: RequestParams,
) -> Result<CommonResult<OAuth2ClientRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:oauth2-client:query").await?;
    let model = client::get_oauth2_client(&ctx.db, id).await?;
    Ok(CommonResult::success(model.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/oauth2-client/page",
    tag = "管理后台 - OAuth2.0 客户端",
    summary = "获得 OAuth2 客户端分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<OAuth2ClientRespVo>>))
)]
async fn get_oauth2_client_page(
    State(ctx): State<Ctx>,
    auth: Authorize,
    params: RequestParams,
) -> Result<CommonResult<PageResult<OAuth2ClientRespVo>>> {
    let page = params.page_param()?;
    let name = params.prop_string("name");
    let status = params.prop_i32("status")?;
    auth.has_permission("system:oauth2-client:query").await?;
    let result = client::get_oauth2_client_page(&ctx.db, page, name.as_deref(), status).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 只返回请求租户内有效期内的访问令牌。
#[utoipa::path(
    get,
    path = "/admin-api/system/oauth2-token/page",
    tag = "管理后台 - OAuth2.0 令牌",
    summary = "获得访问令牌分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("clientId" = Option<String>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<OAuth2AccessTokenRespVo>>))
)]
async fn get_access_token_page(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    params: RequestParams,
) -> Result<CommonResult<PageResult<OAuth2AccessTokenRespVo>>> {
    let page = params.page_param()?;
    let user_id = params.prop_i64("userId")?;
    let user_type = params.prop_i32("userType")?;
    let client_id = params.prop_string("clientId");
    auth.has_permission("system:oauth2-token:page").await?;
    let result = token::get_access_token_page(
        &ctx.db,
        &caller.tenant,
        page,
        user_id,
        user_type,
        client_id.as_deref(),
    )
    .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 强制退出：Java `AdminAuthService#logout(token, LOGOUT_DELETE)`，令牌不存在或属于别的租户时照常返回 `true`。
/// 登出日志的主体是被撤销令牌的用户与用户类型，创建人、更新人与令牌行的删除人是当前管理员。
#[utoipa::path(delete, path = "/admin-api/system/oauth2-token/delete", tag = "管理后台 - OAuth2.0 令牌", summary = "删除访问令牌", params(("accessToken" = String, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_access_token(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    client: ClientInfo,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<bool>> {
    let access_token = params.required("accessToken")?;
    auth.has_permission("system:oauth2-token:delete").await?;
    AuthService::new(&ctx, caller.tenant, &client)
        .with_operator(caller.operator())
        .logout(&access_token, login_log_type::LOGOUT_DELETE)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

/// 批量强制退出：逐个退出，前面的成功不因后面的失败回滚（同 Java）。
#[utoipa::path(delete, path = "/admin-api/system/oauth2-token/delete-list", tag = "管理后台 - OAuth2.0 令牌", summary = "批量删除访问令牌", params(("accessTokens" = Vec<String>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_access_token_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    auth: Authorize,
    client: ClientInfo,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<bool>> {
    let access_tokens = params.required_string_list("accessTokens")?;
    auth.has_permission("system:oauth2-token:delete").await?;
    let service = AuthService::new(&ctx, caller.tenant, &client).with_operator(caller.operator());
    for access_token in access_tokens {
        service
            .logout(&access_token, login_log_type::LOGOUT_DELETE)
            .await?;
    }
    Ok(CommonResult::success(Some(true)))
}
