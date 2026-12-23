use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{NoticeRespVo, NoticeSaveReqVo};
use super::service;
use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/notice/create",
                post(permission(create_notice, "system:notice:create")),
            )
            .route(
                "/system/notice/update",
                put(permission(update_notice, "system:notice:update")),
            )
            .route("/system/notice/delete", delete(delete_notice))
            .route("/system/notice/delete-list", delete(delete_notice_list))
            .route("/system/notice/page", get(get_notice_page))
            .route("/system/notice/get", get(get_notice))
            .route("/system/notice/push", post(push_notice)),
    )
}

#[utoipa::path(post, path = "/admin-api/system/notice/create", tag = "管理后台 - 通知公告", summary = "创建通知公告", request_body = NoticeSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NoticeSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_notice(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/notice/update", tag = "管理后台 - 通知公告", summary = "修改通知公告", request_body = NoticeSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NoticeSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_notice(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notice/delete", tag = "管理后台 - 通知公告", summary = "删除通知公告", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_notice(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notice:delete").await?;
    service::delete_notice(&ctx.db, &caller.tenant, id, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notice/delete-list", tag = "管理后台 - 通知公告", summary = "批量删除通知公告", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_notice_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:notice:delete").await?;
    service::delete_notice_list(&ctx.db, &caller.tenant, &ids, caller.operator()).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notice/page",
    tag = "管理后台 - 通知公告",
    summary = "获取通知公告列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("title" = Option<String>, Query),
        ("status" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<NoticeRespVo>>))
)]
async fn get_notice_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NoticeRespVo>>> {
    let page = params.page_param()?;
    let title = params.prop_string("title");
    let status = params.prop_i32("status")?;
    auth.has_permission("system:notice:query").await?;
    let result = service::get_notice_page(&ctx.db, &caller.tenant, page, title, status).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(get, path = "/admin-api/system/notice/get", tag = "管理后台 - 通知公告", summary = "获得通知公告", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<NoticeRespVo>)))]
async fn get_notice(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<NoticeRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notice:query").await?;
    let notice = service::get_notice(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(notice.map(Into::into)))
}

#[utoipa::path(post, path = "/admin-api/system/notice/push", tag = "管理后台 - 通知公告", summary = "推送通知公告", params(("id" = i64, Query), ("transport" = Option<String>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn push_notice(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    // `@RequestParam(defaultValue = "WEBSOCKET")`：省略与空串都取默认值
    let transport = params
        .optional("transport")
        .filter(|transport| !transport.is_empty());
    let id = params.required_long("id")?;
    auth.has_permission("system:notice:update").await?;
    service::push_notice(
        &ctx.db,
        &ctx.websocket,
        &ctx.sse,
        &caller.tenant,
        id,
        transport.as_deref(),
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}
