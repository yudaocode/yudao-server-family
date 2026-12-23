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
                post(permission(create_post, "system:post:create")),
            )
            .route(
                "/system/post/update",
                put(permission(update_post, "system:post:update")),
            )
            .route("/system/post/delete", delete(delete_post))
            .route("/system/post/delete-list", delete(delete_post_list))
            .route("/system/post/get", get(get_post))
            .route("/system/post/list-all-simple", get(get_simple_post_list))
            .route("/system/post/simple-list", get(get_simple_post_list))
            .route("/system/post/page", get(get_post_page))
            .route(
                "/system/post/export-excel",
                with_operate_type(get(export_post), operate_type::EXPORT),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/post/create", tag = "管理后台 - 岗位", summary = "创建岗位", request_body = PostSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PostSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_post(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/post/update", tag = "管理后台 - 岗位", summary = "修改岗位", request_body = PostSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_post(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<PostSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_post(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/post/delete", tag = "管理后台 - 岗位", summary = "删除岗位", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_post(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:post:delete").await?;
    service::delete_post(&ctx.db, &caller.tenant, id, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/post/delete-list", tag = "管理后台 - 岗位", summary = "批量删除岗位", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_post_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:post:delete").await?;
    service::delete_post_list(&ctx.db, &caller.tenant, &ids, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/post/get", tag = "管理后台 - 岗位", summary = "获得岗位信息", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<PostRespVo>)))]
async fn get_post(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PostRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:post:query").await?;
    let post = service::get_post(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(post.map(Into::into)))
}

/// 只包含开启的岗位，按排序升序。无权限码，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/post/simple-list",
    tag = "管理后台 - 岗位",
    summary = "获取岗位全列表",
    responses((status = 200, body = CommonResult<Vec<PostSimpleRespVo>>))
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
    summary = "获得岗位分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("name" = Option<String>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<PostRespVo>>))
)]
async fn get_post_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<PostRespVo>>> {
    let result = query_post_page(&ctx, &caller, &params, &auth, "system:post:query", false).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 分页与导出共用的查询；导出在参数校验之后不分页。
async fn query_post_page(
    ctx: &Ctx,
    caller: &Caller,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<PostModel>> {
    let status = params.prop_i32("status")?;
    let mut page = params.page_param()?;
    if export {
        page = page.without_paging();
    }
    let code = params.prop_string("code");
    let name = params.prop_string("name");
    auth.has_permission(permission_code).await?;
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
    summary = "岗位管理",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("name" = Option<String>, Query)
    )
)]
async fn export_post(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let list = query_post_page(&ctx, &caller, &params, &auth, "system:post:export", true)
        .await?
        .list;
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
