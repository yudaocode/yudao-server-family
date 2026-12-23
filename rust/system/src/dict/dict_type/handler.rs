use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{DictTypeRespVo, DictTypeSaveReqVo, DictTypeSimpleRespVo};
use super::service;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::dict_type::Model as DictTypeModel;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/dict-type/create",
                post(permission(create_dict_type, "system:dict:create")),
            )
            .route(
                "/system/dict-type/update",
                put(permission(update_dict_type, "system:dict:update")),
            )
            .route("/system/dict-type/delete", delete(delete_dict_type))
            .route(
                "/system/dict-type/delete-list",
                delete(delete_dict_type_list),
            )
            .route("/system/dict-type/page", get(get_dict_type_page))
            .route(
                "/system/dict-type/export-excel",
                with_operate_type(get(export_dict_type), operate_type::EXPORT),
            )
            .route("/system/dict-type/get", get(get_dict_type))
            .route(
                "/system/dict-type/list-all-simple",
                get(get_simple_dict_type_list),
            )
            .route(
                "/system/dict-type/simple-list",
                get(get_simple_dict_type_list),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/dict-type/create", tag = "管理后台 - 字典类型", summary = "创建字典类型", request_body = DictTypeSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_dict_type(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DictTypeSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_dict_type(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/dict-type/update", tag = "管理后台 - 字典类型", summary = "修改字典类型", request_body = DictTypeSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_dict_type(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DictTypeSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_dict_type(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dict-type/delete", tag = "管理后台 - 字典类型", summary = "删除字典类型", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_dict_type(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:dict:delete").await?;
    service::delete_dict_type(&ctx.db, id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dict-type/delete-list", tag = "管理后台 - 字典类型", summary = "批量删除字典类型", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_dict_type_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("system:dict:delete").await?;
    // 空集合在 service 的 selectByIds 处报错（权限判定之后）
    let ids = yudao_framework::db::select_ids(&ids)?;
    service::delete_dict_type_list(&ctx.db, &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/dict-type/page",
    tag = "管理后台 - 字典类型",
    summary = "获得字典类型的分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("type" = Option<String>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<DictTypeRespVo>>))
)]
async fn get_dict_type_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<DictTypeRespVo>>> {
    let result = query_dict_type_page(&ctx, &params, &auth, "system:dict:query", false).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_dict_type_page(
    ctx: &Ctx,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<DictTypeModel>> {
    let mut page = params.page_param()?;
    let kind = params.prop_string("type");
    let name = params.prop_string("name");
    // 类型转换失败（绑定错误）先于 @Size 校验
    let status = params.prop_i32("status")?;
    let create_time = params.prop_datetime_range_format_first("createTime")?;
    if kind
        .as_deref()
        .is_some_and(|kind| kind.encode_utf16().count() > 100)
    {
        return Err(Error::invalid_param("字典类型类型长度不能超过100个字符"));
    }
    if export {
        page = page.without_paging();
    }
    auth.has_permission(permission_code).await?;
    service::get_dict_type_page(
        &ctx.db,
        page,
        name.as_deref(),
        kind.as_deref(),
        status,
        create_time,
    )
    .await
}

/// Java 用 `system:dict:query` 权限码（前端按钮是 `system:dict:export`），按 Java 对齐。
#[utoipa::path(
    get,
    path = "/admin-api/system/dict-type/export-excel",
    tag = "管理后台 - 字典类型",
    summary = "导出数据类型",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("type" = Option<String>, Query),
        ("name" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_dict_type(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_dict_type_page(&ctx, &params, &auth, "system:dict:query", true)
        .await?
        .list;
    let dict = load_dict_table(&ctx.db, &[dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new("数据", &["字典主键", "字典名称", "字典类型", "状态"]);
    for kind in list {
        sheet.push(excel_row![
            kind.id,
            kind.name,
            kind.r#type,
            dict.cell(dict_types::COMMON_STATUS, Some(kind.status)),
        ]);
    }
    ExcelFile::write("字典类型.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/system/dict-type/get", tag = "管理后台 - 字典类型", summary = "查询字典类型详细", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<DictTypeRespVo>)))]
async fn get_dict_type(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<DictTypeRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:dict:query").await?;
    let model = service::get_dict_type(&ctx.db, id).await?;
    Ok(CommonResult::success(model.map(Into::into)))
}

/// 包含禁用的字典类型，不排序。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/dict-type/simple-list",
    tag = "管理后台 - 字典类型",
    summary = "获得全部字典类型列表",
    responses((status = 200, body = CommonResult<Vec<DictTypeSimpleRespVo>>))
)]
async fn get_simple_dict_type_list(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<DictTypeSimpleRespVo>>> {
    let list = service::get_dict_type_list(&ctx.db).await?;
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|model| DictTypeSimpleRespVo {
                id: JsonLong(model.id),
                name: model.name,
                r#type: model.r#type,
            })
            .collect(),
    )))
}
