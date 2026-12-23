use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{TenantPackageRespVo, TenantPackageSaveReqVo, TenantPackageSimpleRespVo};
use super::service::TenantPackageService;
use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/tenant-package/create",
                post(permission(create, "system:tenant-package:create")),
            )
            .route(
                "/system/tenant-package/update",
                put(permission(update, "system:tenant-package:update")),
            )
            .route("/system/tenant-package/delete", delete(delete_one))
            .route("/system/tenant-package/delete-list", delete(delete_list))
            .route("/system/tenant-package/get", get(get_one))
            .route("/system/tenant-package/page", get(page))
            .route("/system/tenant-package/get-simple-list", get(simple_list))
            .route("/system/tenant-package/simple-list", get(simple_list)),
    )
}

#[utoipa::path(post, path = "/admin-api/system/tenant-package/create", tag = "管理后台 - 租户套餐", summary = "创建租户套餐", request_body = TenantPackageSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<TenantPackageSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = TenantPackageService::new(&ctx, &caller)
        .create_tenant_package(req)
        .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/tenant-package/update", tag = "管理后台 - 租户套餐", summary = "更新租户套餐", request_body = TenantPackageSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<TenantPackageSaveReqVo>,
) -> Result<CommonResult<bool>> {
    TenantPackageService::new(&ctx, &caller)
        .update_tenant_package(req)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/tenant-package/delete", tag = "管理后台 - 租户套餐", summary = "删除租户套餐", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_one(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:tenant-package:delete").await?;
    TenantPackageService::new(&ctx, &caller)
        .delete_tenant_package(id)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/tenant-package/delete-list", tag = "管理后台 - 租户套餐", summary = "批量删除租户套餐", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:tenant-package:delete").await?;
    TenantPackageService::new(&ctx, &caller)
        .delete_tenant_package_list(&ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/tenant-package/get", tag = "管理后台 - 租户套餐", summary = "获得租户套餐", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<TenantPackageRespVo>)))]
async fn get_one(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<TenantPackageRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:tenant-package:query").await?;
    let package = TenantPackageService::new(&ctx, &caller)
        .get_tenant_package(id)
        .await?;
    Ok(CommonResult::success(package.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/tenant-package/page",
    tag = "管理后台 - 租户套餐",
    summary = "获得租户套餐分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("remark" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<TenantPackageRespVo>>))
)]
async fn page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<TenantPackageRespVo>>> {
    let page = params.page_param()?;
    let name = params.prop_string("name");
    let status = params.prop_i32("status")?;
    let remark = params.prop_string("remark");
    let create_time = params.prop_datetime_range_format_first("createTime")?;
    auth.has_permission("system:tenant-package:query").await?;
    let result = TenantPackageService::new(&ctx, &caller)
        .get_tenant_package_page(
            page,
            name.as_deref(),
            status,
            remark.as_deref(),
            create_time,
        )
        .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 只包含开启的套餐。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/tenant-package/simple-list",
    tag = "管理后台 - 租户套餐",
    summary = "获取租户套餐精简信息列表",
    responses((status = 200, body = CommonResult<Vec<TenantPackageSimpleRespVo>>))
)]
async fn simple_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<TenantPackageSimpleRespVo>>> {
    let list = TenantPackageService::new(&ctx, &caller)
        .get_enable_list()
        .await?;
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|package| TenantPackageSimpleRespVo {
                id: JsonLong(package.id),
                name: package.name,
            })
            .collect(),
    )))
}
