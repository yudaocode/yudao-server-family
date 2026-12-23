//! Java `DataSourceConfigController`：数据源配置的增删改查。路由装配见 `mod.rs` 的 `admin_router`。

use axum::extract::State;
use sea_orm::QueryOrder;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::{Authorize, Caller};
use yudao_framework::web::{RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{DataSourceConfigRespVo, DataSourceConfigSaveReqVo};
use super::jdbc::{ID_MASTER, master_config};
use super::repo::{configs, select_by_id};
use super::service::{
    create_data_source_config, delete_data_source_config_list, update_data_source_config,
};
use crate::InfraCtx;
use crate::entity::data_source_config::Column;
use crate::enums::error_code::DATA_SOURCE_CONFIG_NOT_EXISTS;

#[utoipa::path(post, path = "/admin-api/infra/data-source-config/create", tag = "管理后台 - 数据源配置", summary = "创建数据源配置", request_body = DataSourceConfigSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
pub(super) async fn create(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DataSourceConfigSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = create_data_source_config(&ctx, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/data-source-config/update", tag = "管理后台 - 数据源配置", summary = "更新数据源配置", request_body = DataSourceConfigSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
pub(super) async fn update(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<DataSourceConfigSaveReqVo>,
) -> Result<CommonResult<bool>> {
    update_data_source_config(&ctx, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/data-source-config/delete", tag = "管理后台 - 数据源配置", summary = "删除数据源配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
pub(super) async fn delete_one(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:data-source-config:delete")
        .await?;
    if select_by_id(&ctx.db, id).await?.is_none() {
        return Err(Error::service(DATA_SOURCE_CONFIG_NOT_EXISTS));
    }
    delete_data_source_config_list(&ctx.db, &[id], auth.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/data-source-config/delete-list", tag = "管理后台 - 数据源配置", summary = "批量删除数据源配置", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
pub(super) async fn delete_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("infra:data-source-config:delete")
        .await?;
    delete_data_source_config_list(&ctx.db, &ids, auth.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/data-source-config/get", tag = "管理后台 - 数据源配置", summary = "获得数据源配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<DataSourceConfigRespVo>)))]
pub(super) async fn get_one(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<DataSourceConfigRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:data-source-config:query")
        .await?;
    if id == ID_MASTER {
        return Ok(CommonResult::success(
            ctx.datasource.master_url.as_deref().and_then(master_config),
        ));
    }
    Ok(CommonResult::success(
        select_by_id(&ctx.db, id).await?.map(Into::into),
    ))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/data-source-config/list",
    tag = "管理后台 - 数据源配置",
    summary = "获得数据源配置列表",
    responses((status = 200, body = CommonResult<Vec<DataSourceConfigRespVo>>))
)]
pub(super) async fn list(
    State(ctx): State<InfraCtx>,
) -> Result<CommonResult<Vec<DataSourceConfigRespVo>>> {
    let mut result: Vec<DataSourceConfigRespVo> = ctx
        .datasource
        .master_url
        .as_deref()
        .and_then(master_config)
        .into_iter()
        .collect();
    result.extend(
        configs()
            .order_by_asc(Column::Id)
            .all(&ctx.db)
            .await?
            .into_iter()
            .map(Into::into),
    );
    Ok(CommonResult::success(Some(result)))
}
