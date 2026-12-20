use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageParam, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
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
                permission(post(create_config), "infra:config:create"),
            )
            .route(
                "/infra/config/update",
                permission(put(update_config), "infra:config:update"),
            )
            .route(
                "/infra/config/delete",
                permission(delete(delete_config), "infra:config:delete"),
            )
            .route(
                "/infra/config/delete-list",
                permission(delete(delete_config_list), "infra:config:delete"),
            )
            .route(
                "/infra/config/get",
                permission(get(get_config), "infra:config:query"),
            )
            .route("/infra/config/get-value-by-key", get(get_config_key))
            .route(
                "/infra/config/page",
                permission(get(get_config_page), "infra:config:query"),
            )
            .route(
                "/infra/config/export-excel",
                with_operate_type(
                    permission(get(export_config), "infra:config:export"),
                    operate_type::EXPORT,
                ),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/infra/config/create", tag = "管理后台 - 参数配置", summary = "创建参数配置", request_body = ConfigSaveReqVo)]
async fn create_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<ConfigSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/config/update", tag = "管理后台 - 参数配置", summary = "修改参数配置", request_body = ConfigSaveReqVo)]
async fn update_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<ConfigSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/config/delete", tag = "管理后台 - 参数配置", summary = "删除参数配置", params(("id" = i64, Query)))]
async fn delete_config(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_config(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/config/delete-list", tag = "管理后台 - 参数配置", summary = "批量删除参数配置", params(("ids" = Vec<i64>, Query)))]
async fn delete_config_list(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_config_list(&ctx.db, &params.required_long_list("ids")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/config/get", tag = "管理后台 - 参数配置", summary = "获得参数配置", params(("id" = i64, Query)))]
async fn get_config(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<ConfigRespVo>> {
    let config = service::get_config(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(config.map(Into::into)))
}

/// 无权限码，只需登录。
#[utoipa::path(get, path = "/admin-api/infra/config/get-value-by-key", tag = "管理后台 - 参数配置", summary = "根据参数键名查询参数值", params(("key" = String, Query)))]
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
    summary = "获取参数配置分页"
)]
async fn get_config_page(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<ConfigRespVo>>> {
    let page = params.page_param()?;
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
    summary = "导出参数配置"
)]
async fn export_config(State(ctx): State<InfraCtx>, params: RequestParams) -> Result<ExcelFile> {
    params.prop_i32("pageNo")?;
    params.prop_i32("pageSize")?;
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
