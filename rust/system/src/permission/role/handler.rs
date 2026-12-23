use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{RoleRespVo, RoleSaveReqVo};
use super::repo::{RolePage, RolePageQuery};
use super::service::RoleService;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::role::Model as RoleModel;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/role/create",
                post(permission(create_role, "system:role:create")),
            )
            .route(
                "/system/role/update",
                put(permission(update_role, "system:role:update")),
            )
            .route("/system/role/delete", delete(delete_role))
            .route("/system/role/delete-list", delete(delete_role_list))
            .route("/system/role/get", get(get_role))
            .route("/system/role/page", get(get_role_page))
            .route(
                "/system/role/export-excel",
                with_operate_type(get(export_role), operate_type::EXPORT),
            )
            .route("/system/role/list-all-simple", get(get_simple_role_list))
            .route("/system/role/simple-list", get(get_simple_role_list)),
    )
}

#[utoipa::path(post, path = "/admin-api/system/role/create", tag = "管理后台 - 角色", summary = "创建角色", request_body = RoleSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_role(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<RoleSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = RoleService::new(&ctx, &caller).create_role(req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/role/update", tag = "管理后台 - 角色", summary = "修改角色", request_body = RoleSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_role(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<RoleSaveReqVo>,
) -> Result<CommonResult<bool>> {
    RoleService::new(&ctx, &caller).update_role(req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/role/delete", tag = "管理后台 - 角色", summary = "删除角色", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_role(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:role:delete").await?;
    RoleService::new(&ctx, &caller).delete_role(id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/role/delete-list", tag = "管理后台 - 角色", summary = "批量删除角色", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_role_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("system:role:delete").await?;
    RoleService::new(&ctx, &caller)
        .delete_role_list(&ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/role/get", tag = "管理后台 - 角色", summary = "获得角色信息", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<RoleRespVo>)))]
async fn get_role(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<RoleRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:role:query").await?;
    let role = RoleService::new(&ctx, &caller).get_role(id).await?;
    Ok(CommonResult::success(role.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/role/page",
    tag = "管理后台 - 角色",
    summary = "获得角色分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("code" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<RoleRespVo>>))
)]
async fn get_role_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<RoleRespVo>>> {
    let result = query_role_page(&ctx, &caller, &params, &auth, "system:role:query", false).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

fn role_page(params: &RequestParams) -> Result<RolePage> {
    let field = |name: &str, default| {
        if params.all(name).is_empty() {
            Ok(Some(default))
        } else {
            params.prop_i32(name)
        }
    };
    Ok(RolePage {
        number: field("pageNo", 1)?,
        size: field("pageSize", 10)?,
    })
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_role_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<RoleModel>> {
    let query = RolePageQuery {
        name: params.prop_string("name"),
        code: params.prop_string("code"),
        status: params.prop_i32("status")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    // 只有导出标了 @Valid。分页接口保留显式空值，鉴权通过后才进入 MyBatis-Plus 的拆箱逻辑。
    let page = if export {
        params.page_param()?;
        RolePage {
            number: Some(1),
            size: Some(-1),
        }
    } else {
        role_page(params)?
    };
    auth.has_permission(permission_code).await?;
    RoleService::new(ctx, caller)
        .get_role_page(page, query)
        .await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/role/export-excel",
    tag = "管理后台 - 角色",
    summary = "导出角色 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("code" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_role(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_role_page(&ctx, &caller, &params, &auth, "system:role:export", true)
        .await?
        .list;
    let dict = load_dict_table(
        &ctx.db,
        &[dict_types::COMMON_STATUS, dict_types::DATA_SCOPE],
    )
    .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "角色序号",
            "角色名称",
            "角色标志",
            "角色排序",
            "角色状态",
            "数据范围",
        ],
    );
    for role in list {
        sheet.push(excel_row![
            role.id,
            role.name,
            role.code,
            role.sort,
            dict.cell(dict_types::COMMON_STATUS, Some(role.status)),
            dict.cell(dict_types::DATA_SCOPE, Some(role.data_scope)),
        ]);
    }
    ExcelFile::write("角色数据.xls", sheet).await
}

/// 只包含开启的角色，返回完整字段（Java 返回 `RoleRespVO`）。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/role/simple-list",
    tag = "管理后台 - 角色",
    summary = "获取角色精简信息列表",
    responses((status = 200, body = CommonResult<Vec<RoleRespVo>>))
)]
async fn get_simple_role_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<RoleRespVo>>> {
    let list = RoleService::new(&ctx, &caller)
        .get_enable_role_list()
        .await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn role_page_only_defaults_missing_values() {
        let bind = |query| role_page(&RequestParams::from_query(query));
        let page = bind("").unwrap();
        assert_eq!((page.number, page.size), (Some(1), Some(10)));
        let page = bind("pageNo=&pageSize=-1").unwrap();
        assert_eq!((page.number, page.size), (None, Some(-1)));
        assert_eq!(bind("pageSize=-5").unwrap().size, Some(-5));
        assert!(bind("pageSize=a").is_err());
    }
}
