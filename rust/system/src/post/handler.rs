use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::{OPERATE_TYPE_EXPORT, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{PostRespVo, PostSaveReqVo, PostSimpleRespVo};
use super::service;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::post::Model as PostModel;
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/post/create",
                permission(post(create_post), "system:post:create"),
            )
            .route(
                "/system/post/update",
                permission(put(update_post), "system:post:update"),
            )
            .route(
                "/system/post/delete",
                permission(delete(delete_post), "system:post:delete"),
            )
            .route(
                "/system/post/delete-list",
                permission(delete(delete_post_list), "system:post:delete"),
            )
            .route(
                "/system/post/get",
                permission(get(get_post), "system:post:query"),
            )
            .route("/system/post/list-all-simple", get(get_simple_post_list))
            .route("/system/post/simple-list", get(get_simple_post_list))
            .route(
                "/system/post/page",
                permission(get(get_post_page), "system:post:query"),
            )
            .route(
                "/system/post/export-excel",
                with_operate_type(
                    permission(get(export_post), "system:post:export"),
                    OPERATE_TYPE_EXPORT,
                ),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/post/create", tag = "管理后台 - 岗位", summary = "创建岗位", request_body = PostSaveReqVo)]
async fn create_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PostSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_post(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/post/update", tag = "管理后台 - 岗位", summary = "修改岗位", request_body = PostSaveReqVo)]
async fn update_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PostSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_post(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/post/delete", tag = "管理后台 - 岗位", summary = "删除岗位", params(("id" = i64, Query)))]
async fn delete_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    service::delete_post(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/post/delete-list", tag = "管理后台 - 岗位", summary = "批量删除岗位", params(("ids" = Vec<i64>, Query)))]
async fn delete_post_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    service::delete_post_list(&ctx.db, &caller.tenant, &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/post/get", tag = "管理后台 - 岗位", summary = "获得岗位信息", params(("id" = i64, Query)))]
async fn get_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PostRespVo>> {
    let id = params.required_long("id")?;
    let post = service::get_post(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(post.map(Into::into)))
}

/// 只包含开启的岗位，按排序升序。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/post/simple-list",
    tag = "管理后台 - 岗位",
    summary = "获取岗位全列表"
)]
async fn get_simple_post_list(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<Vec<PostSimpleRespVo>>> {
    let list = service::get_enable_post_list(&ctx.db, &caller.tenant).await?;
    Ok(CommonResult::success(Some(
        list.into_iter()
            .map(|post| PostSimpleRespVo {
                id: JsonLong(post.id),
                name: post.name,
            })
            .collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/post/page",
    tag = "管理后台 - 岗位",
    summary = "获得岗位分页列表"
)]
async fn get_post_page(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<PostRespVo>>> {
    let result = query_post_page(&ctx, &caller, &params, false).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_post_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    export: bool,
) -> Result<PageResult<PostModel>> {
    let mut page = params.page_param()?;
    if export {
        page = page.without_paging();
    }
    let code = params.prop_string("code");
    let name = params.prop_string("name");
    let status = params.prop_i32("status")?;
    service::get_post_page(
        &ctx.db,
        &caller.tenant,
        page,
        code.as_deref(),
        name.as_deref(),
        status,
    )
    .await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/post/export-excel",
    tag = "管理后台 - 岗位",
    summary = "岗位管理"
)]
async fn export_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_post_page(&ctx, &caller, &params, true).await?.list;
    let dict = load_dict_table(&ctx.db, &[dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "岗位列表",
        &["岗位序号", "岗位名称", "岗位编码", "岗位排序", "状态"],
    );
    for post in list {
        sheet.push(excel_row![
            post.id,
            post.name,
            post.code,
            post.sort,
            dict.cell(dict_types::COMMON_STATUS, Some(post.status)),
        ]);
    }
    ExcelFile::write("岗位数据.xls", sheet).await
}
