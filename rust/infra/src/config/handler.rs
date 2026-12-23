use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageParam, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{ConfigRespVo, ConfigSaveReqVo};
use super::repo::ConfigPageQuery;
use super::service;
use crate::InfraCtx;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/infra/config/create",
                post(permission(create_config, "infra:config:create")),
            )
            .route(
                "/infra/config/update",
                put(permission(update_config, "infra:config:update")),
            )
            .route("/infra/config/delete", delete(delete_config))
            .route("/infra/config/delete-list", delete(delete_config_list))
            .route("/infra/config/get", get(get_config))
            .route("/infra/config/get-value-by-key", get(get_config_key))
            .route("/infra/config/page", get(get_config_page))
            .route(
                "/infra/config/export-excel",
                with_operate_type(get(export_config), operate_type::EXPORT),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/infra/config/create", tag = "管理后台 - 参数配置", summary = "创建参数配置", request_body = ConfigSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<ConfigSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/config/update", tag = "管理后台 - 参数配置", summary = "修改参数配置", request_body = ConfigSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<ConfigSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/config/delete", tag = "管理后台 - 参数配置", summary = "删除参数配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:config:delete").await?;
    service::delete_config(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/config/delete-list", tag = "管理后台 - 参数配置", summary = "批量删除参数配置", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_config_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("infra:config:delete").await?;
    // 空集合在 service 的 selectByIds 处报错（权限判定之后）
    let ids = yudao_framework::db::select_ids(&ids)?;
    service::delete_config_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/config/get", tag = "管理后台 - 参数配置", summary = "获得参数配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<ConfigRespVo>)))]
async fn get_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<ConfigRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:config:query").await?;
    let config = service::get_config(&ctx.db, id).await?;
    Ok(CommonResult::success(config.map(Into::into)))
}

/// 无权限码，只需登录。
#[utoipa::path(get, path = "/admin-api/infra/config/get-value-by-key", tag = "管理后台 - 参数配置", summary = "根据参数键名查询参数值", params(("key" = String, Query)), responses((status = 200, body = CommonResult<String>)))]
async fn get_config_key(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<String>> {
    let key = params.required("key")?;
    Ok(CommonResult::success(
        service::get_config_value_by_key(&ctx.db, &key).await?,
    ))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/config/page",
    tag = "管理后台 - 参数配置",
    summary = "获取参数配置分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("key" = Option<String>, Query),
        ("type" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<ConfigRespVo>>))
)]
async fn get_config_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<ConfigRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("infra:config:query").await?;
    let result = service::get_config_page(&ctx.db, page, config_page_query(&params)?).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

fn config_page_query(params: &RequestParams) -> Result<ConfigPageQuery> {
    Ok(ConfigPageQuery {
        name: params.prop_string("name"),
        key: params.prop_string("key"),
        kind: params.prop_i32("type")?,
        create_time: params.prop_datetime_range("createTime")?,
    })
}

/// Java `exportConfig`：参数对象没有 `@Valid`，分页参数只做类型绑定、不校验范围。
#[utoipa::path(
    get,
    path = "/admin-api/infra/config/export-excel",
    tag = "管理后台 - 参数配置",
    summary = "导出参数配置",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("key" = Option<String>, Query),
        ("type" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    params.prop_i32("pageNo")?;
    params.prop_i32("pageSize")?;
    auth.has_permission("infra:config:export").await?;
    let query = config_page_query(&params)?;
    let page = PageParam::default().without_paging();
    let list = service::get_config_page(&ctx.db, page, query).await?.list;
    let dict = ctx
        .dict_table(&[dict_types::CONFIG_TYPE, dict_types::BOOLEAN_STRING])
        .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "参数配置序号",
            "参数分类",
            "参数名称",
            "参数键名",
            "参数键值",
            "参数类型",
            "是否可见",
            "备注",
            "创建时间",
        ],
    );
    for config in list {
        sheet.push(excel_row![
            config.id,
            config.category,
            config.name,
            config.config_key,
            config.value,
            dict.cell(dict_types::CONFIG_TYPE, Some(config.r#type)),
            dict.cell(dict_types::BOOLEAN_STRING, Some(config.visible)),
            config.remark,
            config.create_time,
        ]);
    }
    ExcelFile::write("参数配置.xls", sheet).await
}
