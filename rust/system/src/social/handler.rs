use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::with_sanitize_keys;
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{
    SocialClientRespVo, SocialClientSaveReqVo, SocialUserBindReqVo, SocialUserRespVo,
    SocialUserUnbindReqVo,
};
use super::service::{self, SocialClientPageQuery, SocialUserPageQuery};
use crate::Ctx;

/// 绑定接口的访问、错误日志另外删除授权码与 state（Java 原样记录）。
const BIND_LOG_SANITIZE_KEYS: &[&str] = &["code", "state"];

/// Java `SocialUserController`、`SocialClientController`。`send-subscribe-message`（小程序订阅消息测试）不在本模块范围。
pub(crate) fn admin_router() -> Router<Ctx> {
    let bind = with_sanitize_keys(
        Access::AUTHENTICATED
            .apply(Router::new().route("/system/social-user/bind", post(social_bind))),
        BIND_LOG_SANITIZE_KEYS,
    );
    let authenticated = Access::AUTHENTICATED.apply(
        Router::new()
            .route("/system/social-user/unbind", delete(social_unbind))
            .route(
                "/system/social-user/get-bind-list",
                get(get_bind_social_user_list),
            )
            .route("/system/social-user/get", get(get_social_user))
            .route("/system/social-user/page", get(get_social_user_page))
            .route(
                "/system/social-client/create",
                post(permission(
                    create_social_client,
                    "system:social-client:create",
                )),
            )
            .route(
                "/system/social-client/update",
                put(permission(
                    update_social_client,
                    "system:social-client:update",
                )),
            )
            .route("/system/social-client/delete", delete(delete_social_client))
            .route(
                "/system/social-client/delete-list",
                delete(delete_social_client_list),
            )
            .route("/system/social-client/get", get(get_social_client))
            .route("/system/social-client/page", get(get_social_client_page)),
    );
    bind.merge(authenticated)
}

// ========== 社交用户 ==========

/// 本人的绑定、解绑与绑定列表按登录用户自己的租户读写，不随 `visit-tenant-id` 切换（Java 这三个接口不在
/// `ignore-visit-urls` 里，访问其它租户时会在目标租户写入或清理本人编号的绑定）。
fn own_tenant(caller: &Caller) -> TenantCtx {
    match caller.tenant {
        TenantCtx::Tenant(_) => TenantCtx::Tenant(caller.user.tenant_id),
        TenantCtx::Ignore(reason) => TenantCtx::Ignore(reason),
    }
}

#[utoipa::path(post, path = "/admin-api/system/social-user/bind", tag = "管理后台 - 社交用户", summary = "社交绑定，使用 code 授权码", request_body = SocialUserBindReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn social_bind(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SocialUserBindReqVo>,
) -> Result<CommonResult<bool>> {
    service::bind_social_user(
        &ctx,
        &own_tenant(&caller),
        caller.user.id,
        user_type::ADMIN,
        req.r#type.unwrap_or_default(),
        req.code.as_deref().unwrap_or_default(),
        req.state.as_deref().unwrap_or_default(),
        caller.operator(),
        service::BindPurpose::Profile,
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/social-user/unbind", tag = "管理后台 - 社交用户", summary = "取消社交绑定", request_body = SocialUserUnbindReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn social_unbind(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SocialUserUnbindReqVo>,
) -> Result<CommonResult<bool>> {
    service::unbind_social_user(
        &ctx,
        &own_tenant(&caller),
        caller.user.id,
        user_type::ADMIN,
        req.r#type,
        req.openid,
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/social-user/get-bind-list",
    tag = "管理后台 - 社交用户",
    summary = "获得绑定社交用户列表",
    responses((status = 200, body = CommonResult<Vec<SocialUserRespVo>>))
)]
async fn get_bind_social_user_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<SocialUserRespVo>>> {
    let list = service::get_social_user_list(
        &ctx.db,
        &own_tenant(&caller),
        caller.user.id,
        user_type::ADMIN,
    )
    .await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(SocialUserRespVo::brief).collect(),
    )))
}

#[utoipa::path(get, path = "/admin-api/system/social-user/get", tag = "管理后台 - 社交用户", summary = "获得社交用户", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<SocialUserRespVo>)))]
async fn get_social_user(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<SocialUserRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:social-user:query").await?;
    let user = service::get_social_user(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(user.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/social-user/page",
    tag = "管理后台 - 社交用户",
    summary = "获得社交用户分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("type" = Option<i32>, Query),
        ("nickname" = Option<String>, Query),
        ("openid" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<SocialUserRespVo>>))
)]
async fn get_social_user_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<SocialUserRespVo>>> {
    let page = params.page_param()?;
    let query = SocialUserPageQuery {
        r#type: params.prop_i32("type")?,
        nickname: params.prop_string("nickname"),
        openid: params.prop_string("openid"),
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:social-user:query").await?;
    let result = service::get_social_user_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

// ========== 社交客户端 ==========

#[utoipa::path(post, path = "/admin-api/system/social-client/create", tag = "管理后台 - 社交客户端", summary = "创建社交客户端", request_body = SocialClientSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_social_client(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SocialClientSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_social_client(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/social-client/update", tag = "管理后台 - 社交客户端", summary = "更新社交客户端", request_body = SocialClientSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_social_client(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SocialClientSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_social_client(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/social-client/delete", tag = "管理后台 - 社交客户端", summary = "删除社交客户端", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_social_client(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:social-client:delete").await?;
    service::delete_social_client(&ctx.db, &caller.tenant, id, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/social-client/delete-list", tag = "管理后台 - 社交客户端", summary = "批量删除社交客户端", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_social_client_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:social-client:delete").await?;
    service::delete_social_client_list(&ctx.db, &caller.tenant, &ids, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/social-client/get", tag = "管理后台 - 社交客户端", summary = "获得社交客户端", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<SocialClientRespVo>)))]
async fn get_social_client(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<SocialClientRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:social-client:query").await?;
    let client = service::get_social_client(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(client.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/social-client/page",
    tag = "管理后台 - 社交客户端",
    summary = "获得社交客户端分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("socialType" = Option<i32>, Query),
        ("userType" = Option<i32>, Query),
        ("clientId" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<SocialClientRespVo>>))
)]
async fn get_social_client_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<SocialClientRespVo>>> {
    let page = params.page_param()?;
    let query = SocialClientPageQuery {
        name: params.prop_string("name"),
        social_type: params.prop_i32("socialType")?,
        user_type: params.prop_i32("userType")?,
        client_id: params.prop_string("clientId"),
        status: params.prop_i32("status")?,
    };
    auth.has_permission("system:social-client:query").await?;
    let result = service::get_social_client_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[cfg(test)]
mod tests {
    use utoipa::OpenApi;

    #[derive(OpenApi)]
    #[openapi(paths(
        super::social_bind,
        super::social_unbind,
        super::get_bind_social_user_list,
        super::get_social_user,
        super::get_social_user_page,
        super::create_social_client,
        super::update_social_client,
        super::delete_social_client,
        super::delete_social_client_list,
        super::get_social_client,
        super::get_social_client_page
    ))]
    struct ApiDoc;

    #[test]
    fn openapi_matches_java_mapping() {
        let openapi = serde_json::to_value(ApiDoc::openapi()).unwrap();
        for (path, method) in [
            ("/admin-api/system/social-user/bind", "post"),
            ("/admin-api/system/social-user/unbind", "delete"),
            ("/admin-api/system/social-user/get-bind-list", "get"),
            ("/admin-api/system/social-user/get", "get"),
            ("/admin-api/system/social-user/page", "get"),
            ("/admin-api/system/social-client/create", "post"),
            ("/admin-api/system/social-client/update", "put"),
            ("/admin-api/system/social-client/delete", "delete"),
            ("/admin-api/system/social-client/delete-list", "delete"),
            ("/admin-api/system/social-client/get", "get"),
            ("/admin-api/system/social-client/page", "get"),
        ] {
            let item = openapi["paths"][path].as_object().unwrap();
            let methods: Vec<_> = item.keys().collect();
            assert_eq!(methods, [method], "{path}");
        }
    }
}
