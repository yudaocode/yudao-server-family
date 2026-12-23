use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::validation::in_enum_message;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{AppDictDataRespVo, DictDataRespVo, DictDataSaveReqVo, DictDataSimpleRespVo};
use super::service;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::dict_data::Model as DictDataModel;
use crate::enums::dict_types;

pub(crate) fn app_router() -> Router<Ctx> {
    Access::PERMIT_ALL
        .apply(Router::new().route("/system/dict-data/type", get(get_dict_data_list_by_type)))
}

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/dict-data/create",
                post(permission(create_dict_data, "system:dict:create")),
            )
            .route(
                "/system/dict-data/update",
                put(permission(update_dict_data, "system:dict:update")),
            )
            .route("/system/dict-data/delete", delete(delete_dict_data))
            .route(
                "/system/dict-data/delete-list",
                delete(delete_dict_data_list),
            )
            .route(
                "/system/dict-data/list-all-simple",
                get(get_simple_dict_data_list),
            )
            .route(
                "/system/dict-data/simple-list",
                get(get_simple_dict_data_list),
            )
            .route("/system/dict-data/page", get(get_dict_data_page))
            .route(
                "/system/dict-data/export-excel",
                with_operate_type(get(export_dict_data), operate_type::EXPORT),
            )
            .route("/system/dict-data/get", get(get_dict_data)),
    )
}

#[utoipa::path(post, path = "/admin-api/system/dict-data/create", tag = "管理后台 - 字典数据", summary = "新增字典数据", request_body = DictDataSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_dict_data(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DictDataSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_dict_data(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/dict-data/update", tag = "管理后台 - 字典数据", summary = "修改字典数据", request_body = DictDataSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_dict_data(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DictDataSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_dict_data(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dict-data/delete", tag = "管理后台 - 字典数据", summary = "删除字典数据", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_dict_data(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:dict:delete").await?;
    service::delete_dict_data(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/dict-data/delete-list", tag = "管理后台 - 字典数据", summary = "批量删除字典数据", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_dict_data_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:dict:delete").await?;
    service::delete_dict_data_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

/// 只包含开启的字典数据，前端启动时加载。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/app-api/system/dict-data/type",
    tag = "用户 App - 字典数据",
    summary = "根据字典类型查询字典数据信息",
    params(("tenant-id" = i64, Header, description = "租户编号"), ("type" = String, Query, description = "字典类型")),
    security(()),
    responses((status = 200, body = CommonResult<Vec<AppDictDataRespVo>>))
)]
async fn get_dict_data_list_by_type(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<Vec<AppDictDataRespVo>>> {
    let dict_type = params.required("type")?;
    let list = service::get_enable_dict_data_list(&ctx.db, Some(&dict_type)).await?;
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|model| AppDictDataRespVo {
                id: JsonLong(model.id),
                label: model.label,
                value: model.value,
                dict_type: model.dict_type,
            })
            .collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/dict-data/simple-list",
    tag = "管理后台 - 字典数据",
    summary = "获得全部字典数据列表",
    responses((status = 200, body = CommonResult<Vec<DictDataSimpleRespVo>>))
)]
async fn get_simple_dict_data_list(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<DictDataSimpleRespVo>>> {
    let list = service::get_enable_dict_data_list(&ctx.db, None).await?;
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|model| DictDataSimpleRespVo {
                dict_type: model.dict_type,
                value: model.value,
                label: model.label,
                color_type: model.color_type,
                css_class: model.css_class,
            })
            .collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/dict-data/page",
    tag = "管理后台 - 字典数据",
    summary = "获得字典类型的分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("label" = Option<String>, Query),
        ("dictType" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<DictDataRespVo>>))
)]
async fn get_dict_data_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<DictDataRespVo>>> {
    let result = query_dict_data_page(&ctx, &params, &auth, "system:dict:query", false).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_dict_data_page(
    ctx: &Ctx,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<DictDataModel>> {
    let mut page = params.page_param()?;
    let label = params.prop_string("label");
    let dict_type = params.prop_string("dictType");
    let status = params.prop_i32("status")?;
    if label
        .as_deref()
        .is_some_and(|value| value.encode_utf16().count() > 100)
    {
        return Err(Error::invalid_param("字典标签长度不能超过100个字符"));
    }
    if dict_type
        .as_deref()
        .is_some_and(|value| value.encode_utf16().count() > 100)
    {
        return Err(Error::invalid_param("字典类型类型长度不能超过100个字符"));
    }
    in_enum_message(status, &[0, 1], "修改状态必须是 {value}")
        .map_err(|message| Error::invalid_param(&message))?;
    if export {
        page = page.without_paging();
    }
    auth.has_permission(permission_code).await?;
    service::get_dict_data_page(
        &ctx.db,
        page,
        label.as_deref(),
        dict_type.as_deref(),
        status,
    )
    .await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/dict-data/export-excel",
    tag = "管理后台 - 字典数据",
    summary = "导出字典数据",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("label" = Option<String>, Query),
        ("dictType" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    )
)]
async fn export_dict_data(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_dict_data_page(&ctx, &params, &auth, "system:dict:export", true)
        .await?
        .list;
    let dict = load_dict_table(&ctx.db, &[dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "字典编码",
            "字典排序",
            "字典标签",
            "字典键值",
            "字典类型",
            "状态",
        ],
    );
    for data in list {
        sheet.push(excel_row![
            data.id,
            data.sort,
            data.label,
            data.value,
            data.dict_type,
            dict.cell(dict_types::COMMON_STATUS, Some(data.status)),
        ]);
    }
    ExcelFile::write("字典数据.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/system/dict-data/get", tag = "管理后台 - 字典数据", summary = "查询字典数据详细", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<DictDataRespVo>)))]
async fn get_dict_data(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<DictDataRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:dict:query").await?;
    let model = service::get_dict_data(&ctx.db, id).await?;
    Ok(CommonResult::success(model.map(Into::into)))
}
