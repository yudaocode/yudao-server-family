use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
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
                permission(post(create_notice), "system:notice:create"),
            )
            .route(
                "/system/notice/update",
                permission(put(update_notice), "system:notice:update"),
            )
            .route(
                "/system/notice/delete",
                permission(delete(delete_notice), "system:notice:delete"),
            )
            .route(
                "/system/notice/delete-list",
                permission(delete(delete_notice_list), "system:notice:delete"),
            )
            .route(
                "/system/notice/page",
                permission(get(get_notice_page), "system:notice:query"),
            )
            .route(
                "/system/notice/get",
                permission(get(get_notice), "system:notice:query"),
            )
            .route(
                "/system/notice/push",
                permission(post(push_notice), "system:notice:update"),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/notice/create", tag = "管理后台 - 通知公告", summary = "创建通知公告", request_body = NoticeSaveReqVo)]
async fn create_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NoticeSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_notice(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/notice/update", tag = "管理后台 - 通知公告", summary = "修改通知公告", request_body = NoticeSaveReqVo)]
async fn update_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NoticeSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_notice(&ctx.db, &caller.tenant, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notice/delete", tag = "管理后台 - 通知公告", summary = "删除通知公告", params(("id" = i64, Query)))]
async fn delete_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_notice(&ctx.db, &caller.tenant, params.required_long("id")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notice/delete-list", tag = "管理后台 - 通知公告", summary = "批量删除通知公告", params(("ids" = Vec<i64>, Query)))]
async fn delete_notice_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_notice_list(&ctx.db, &caller.tenant, &params.required_long_list("ids")?)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notice/page",
    tag = "管理后台 - 通知公告",
    summary = "获取通知公告列表"
)]
async fn get_notice_page(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NoticeRespVo>>> {
    let page = params.page_param()?;
    let result = service::get_notice_page(
        &ctx.db,
        &caller.tenant,
        page,
        params.prop_string("title"),
        params.prop_i32("status")?,
    )
    .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(get, path = "/admin-api/system/notice/get", tag = "管理后台 - 通知公告", summary = "获得通知公告", params(("id" = i64, Query)))]
async fn get_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<NoticeRespVo>> {
    let notice = service::get_notice(&ctx.db, &caller.tenant, params.required_long("id")?).await?;
    Ok(CommonResult::success(notice.map(Into::into)))
}

#[utoipa::path(post, path = "/admin-api/system/notice/push", tag = "管理后台 - 通知公告", summary = "推送通知公告", params(("id" = i64, Query), ("transport" = Option<String>, Query)))]
async fn push_notice(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    // `@RequestParam(defaultValue = "WEBSOCKET")`：省略与空串都取默认值
    let transport = params
        .optional("transport")
        .filter(|transport| !transport.is_empty());
    service::push_notice(
        &ctx.db,
        &ctx.websocket,
        &ctx.sse,
        &caller.tenant,
        params.required_long("id")?,
        transport.as_deref(),
    )
    .await?;
    Ok(CommonResult::success(Some(true)))
}
