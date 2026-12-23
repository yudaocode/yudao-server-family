use std::sync::LazyLock;

use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use regex::Regex;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{AppTenantRespVo, TenantRespVo, TenantSaveReqVo};
use super::repo::TenantPageQuery;
use super::service::{TenantAdminService, TenantService};
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::tenant::Model as TenantModel;
use crate::enums::dict_types;

pub(crate) fn app_router() -> Router<Ctx> {
    Access::PERMIT_ALL_TENANT_IGNORE.apply(Router::new().route(
        "/system/tenant/get-by-website",
        get(get_app_tenant_by_website),
    ))
}

pub(crate) fn admin_router() -> Router<Ctx> {
    let public = Access::PERMIT_ALL_TENANT_IGNORE.apply(
        Router::new()
            .route("/system/tenant/get-id-by-name", get(get_tenant_id_by_name))
            .route("/system/tenant/simple-list", get(get_tenant_simple_list))
            .route("/system/tenant/get-by-website", get(get_tenant_by_website)),
    );
    let admin = Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/tenant/create",
                post(permission(create_tenant, "system:tenant:create")),
            )
            .route(
                "/system/tenant/update",
                put(permission(update_tenant, "system:tenant:update")),
            )
            .route("/system/tenant/delete", delete(delete_tenant))
            .route("/system/tenant/delete-list", delete(delete_tenant_list))
            .route("/system/tenant/get", get(get_tenant))
            .route("/system/tenant/page", get(get_tenant_page))
            .route(
                "/system/tenant/export-excel",
                with_operate_type(get(export_tenant), operate_type::EXPORT),
            ),
    );
    public.merge(admin)
}

#[utoipa::path(post, path = "/admin-api/system/tenant/create", tag = "管理后台 - 租户", summary = "创建租户", request_body = TenantSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_tenant(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<TenantSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = TenantAdminService::new(&ctx, &caller)
        .create_tenant(req)
        .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/tenant/update", tag = "管理后台 - 租户", summary = "更新租户", request_body = TenantSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_tenant(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<TenantSaveReqVo>,
) -> Result<CommonResult<bool>> {
    TenantAdminService::new(&ctx, &caller)
        .update_tenant(req)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/tenant/delete", tag = "管理后台 - 租户", summary = "删除租户", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_tenant(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:tenant:delete").await?;
    TenantAdminService::new(&ctx, &caller)
        .delete_tenant(id)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/tenant/delete-list", tag = "管理后台 - 租户", summary = "批量删除租户", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_tenant_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("system:tenant:delete").await?;
    TenantAdminService::new(&ctx, &caller)
        .delete_tenant_list(&ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/tenant/get", tag = "管理后台 - 租户", summary = "获得租户", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<TenantRespVo>)))]
async fn get_tenant(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<TenantRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:tenant:query").await?;
    let tenant = TenantAdminService::new(&ctx, &caller)
        .get_tenant(id)
        .await?;
    Ok(CommonResult::success(tenant.map(TenantRespVo::full)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/page",
    tag = "管理后台 - 租户",
    summary = "获得租户分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("contactName" = Option<String>, Query),
        ("contactMobile" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<TenantRespVo>>))
)]
async fn get_tenant_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<TenantRespVo>>> {
    let result =
        query_tenant_page(&ctx, &caller, &params, &auth, "system:tenant:query", false).await?;
    Ok(CommonResult::success(Some(result.map(TenantRespVo::full))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_tenant_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<TenantModel>> {
    let mut page = params.page_param()?;
    if export {
        page = page.without_paging();
    }
    let query = TenantPageQuery {
        name: params.prop_string("name"),
        contact_name: params.prop_string("contactName"),
        contact_mobile: params.prop_string("contactMobile"),
        status: params.prop_i32("status")?,
        create_time: params.prop_datetime_range_format_first("createTime")?,
    };
    auth.has_permission(permission_code).await?;
    TenantAdminService::new(ctx, caller)
        .get_tenant_page(page, query)
        .await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/export-excel",
    tag = "管理后台 - 租户",
    summary = "导出租户 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("contactName" = Option<String>, Query),
        ("contactMobile" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_tenant(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_tenant_page(&ctx, &caller, &params, &auth, "system:tenant:export", true)
        .await?
        .list;
    let dict = load_dict_table(&ctx.db, &[dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "租户编号",
            "租户名",
            "联系人",
            "联系手机",
            "状态",
            "创建时间",
        ],
    );
    for tenant in list {
        sheet.push(excel_row![
            tenant.id,
            tenant.name,
            tenant.contact_name,
            tenant.contact_mobile,
            dict.cell(dict_types::COMMON_STATUS, Some(tenant.status)),
            tenant.create_time,
        ]);
    }
    ExcelFile::write("租户.xls", sheet).await
}

/// 使用租户名，获得租户编号。
///
/// Java：`TenantController#getTenantIdByName`，`@PermitAll`、`@TenantIgnore`。
/// 租户不存在时 `data` 为 `null`。
#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/get-id-by-name",
    tag = "管理后台 - 租户",
    summary = "使用租户名，获得租户编号",
    description = "登录界面，根据用户的租户名，获得租户编号",
    params(("name" = String, Query, description = "租户名", example = "1024")),
    responses((status = 200, body = CommonResult<JsonLong>)),
    security(())
)]
async fn get_tenant_id_by_name(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<JsonLong>> {
    let name = params.required("name")?;
    let tenant = TenantService::new(&ctx).get_tenant_by_name(&name).await?;
    Ok(CommonResult::success(
        tenant.map(|tenant| JsonLong(tenant.id)),
    ))
}

/// 获取租户精简信息列表，只包含开启的租户。
///
/// Java：`TenantController#getTenantSimpleList`，`@PermitAll`、`@TenantIgnore`。
#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/simple-list",
    tag = "管理后台 - 租户",
    summary = "获取租户精简信息列表",
    description = "只包含被开启的租户，用于【首页】功能的选择租户选项",
    responses((status = 200, body = CommonResult<Vec<TenantRespVo>>)),
    security(())
)]
async fn get_tenant_simple_list(State(ctx): State<Ctx>) -> Result<CommonResult<Vec<TenantRespVo>>> {
    let list = TenantService::new(&ctx)
        .get_tenant_list_by_status(common_status::ENABLE)
        .await?;
    Ok(CommonResult::success(Some(
        list.iter().map(TenantRespVo::simple).collect(),
    )))
}

/// Java `@Pattern(regexp = "^[a-zA-Z0-9.-]+(:\\d{1,5})?$")`。
static WEBSITE_PATTERN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[a-zA-Z0-9.-]+(:[0-9]{1,5})?$").expect("合法的正则"));

/// 使用域名，获得租户信息。租户不存在或被禁用时 `data` 为 `null`。
///
/// Java：`TenantController#getTenantByWebsite`，`@PermitAll`、`@TenantIgnore`。
#[utoipa::path(
    get,
    path = "/admin-api/system/tenant/get-by-website",
    tag = "管理后台 - 租户",
    summary = "使用域名，获得租户信息",
    description = "登录界面，根据用户的域名，获得租户信息",
    params(("website" = String, Query, description = "域名", example = "www.iocoder.cn")),
    responses((status = 200, body = CommonResult<TenantRespVo>)),
    security(())
)]
async fn get_tenant_by_website(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<TenantRespVo>> {
    let tenant = tenant_by_website(&ctx, params).await?;
    Ok(CommonResult::success(
        tenant.as_ref().map(TenantRespVo::simple),
    ))
}

#[utoipa::path(
    get,
    path = "/app-api/system/tenant/get-by-website",
    tag = "用户 App - 租户",
    summary = "使用域名，获得租户信息",
    params(("website" = String, Query, description = "域名")),
    security(()),
    responses((status = 200, body = CommonResult<AppTenantRespVo>))
)]
async fn get_app_tenant_by_website(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<AppTenantRespVo>> {
    let tenant = tenant_by_website(&ctx, params).await?;
    Ok(CommonResult::success(tenant.map(|tenant| {
        AppTenantRespVo {
            id: JsonLong(tenant.id),
            name: tenant.name,
        }
    })))
}

async fn tenant_by_website(ctx: &Ctx, params: RequestParams) -> Result<Option<TenantModel>> {
    let website = params.required("website")?;
    if !WEBSITE_PATTERN.is_match(&website) {
        return Err(Error::invalid_param("网站域名格式不正确"));
    }
    Ok(TenantService::new(ctx)
        .get_tenant_by_website(&website)
        .await?
        .filter(|tenant| tenant.status != common_status::DISABLE))
}

#[cfg(test)]
mod tests {
    use utoipa::OpenApi;

    #[derive(OpenApi)]
    #[openapi(paths(
        super::get_tenant_id_by_name,
        super::get_tenant_simple_list,
        super::get_tenant_by_website,
        super::get_app_tenant_by_website
    ))]
    struct ApiDoc;

    fn operation(openapi: &serde_json::Value, path: &str) -> serde_json::Value {
        let item = &openapi["paths"][path];
        let methods: Vec<_> = item.as_object().unwrap().keys().collect();
        assert_eq!(methods, ["get"], "{path}");
        item["get"].clone()
    }

    /// 路径、方法和参数位置与 Java `TenantController` 一致。
    #[test]
    fn openapi_matches_java_mapping() {
        let openapi = serde_json::to_value(ApiDoc::openapi()).unwrap();
        for (path, param) in [
            ("/admin-api/system/tenant/get-id-by-name", Some("name")),
            ("/admin-api/system/tenant/simple-list", None),
            ("/admin-api/system/tenant/get-by-website", Some("website")),
            ("/app-api/system/tenant/get-by-website", Some("website")),
        ] {
            let op = operation(&openapi, path);
            let params = op["parameters"].as_array().cloned().unwrap_or_default();
            match param {
                Some(name) => {
                    assert_eq!(params.len(), 1, "{path}");
                    assert_eq!(params[0]["name"], name);
                    assert_eq!(params[0]["in"], "query");
                    assert_eq!(params[0]["required"], true);
                }
                None => assert!(params.is_empty(), "{path}"),
            }
        }
    }

    #[test]
    fn website_pattern_matches_java() {
        for ok in ["www.iocoder.cn", "127.0.0.1:48080", "a-b.c"] {
            assert!(super::WEBSITE_PATTERN.is_match(ok), "{ok}");
        }
        for bad in ["http://a.cn", "a.cn/x", "a.cn:123456", "a.cn:８０", "a b"] {
            assert!(!super::WEBSITE_PATTERN.is_match(bad), "{bad}");
        }
    }
}
