use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::without_access_log;
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{
    MessagePageQuery, NotifyMessageRespVo, NotifyTemplateRespVo, NotifyTemplateSaveReqVo,
    NotifyTemplateSendReqVo, NotifyTemplateSimpleRespVo, TemplatePageQuery,
};
use super::service;
use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    let template = Router::new()
        .route(
            "/system/notify-template/create",
            post(permission(create_template, "system:notify-template:create")),
        )
        .route(
            "/system/notify-template/update",
            put(permission(update_template, "system:notify-template:update")),
        )
        .route("/system/notify-template/delete", delete(delete_template))
        .route(
            "/system/notify-template/delete-list",
            delete(delete_template_list),
        )
        .route("/system/notify-template/get", get(get_template))
        .route("/system/notify-template/page", get(get_template_page))
        .route(
            "/system/notify-template/list-all-simple",
            get(get_simple_templates),
        )
        .route(
            "/system/notify-template/simple-list",
            get(get_simple_templates),
        )
        .route(
            "/system/notify-template/send-notify",
            post(permission(
                send_notify,
                "system:notify-template:send-notify",
            )),
        );
    let message = Router::new()
        .route("/system/notify-message/get", get(get_message))
        .route("/system/notify-message/page", get(get_message_page))
        .route("/system/notify-message/my-page", get(get_my_message_page))
        .route("/system/notify-message/update-read", put(update_read))
        .route(
            "/system/notify-message/update-all-read",
            put(update_all_read),
        )
        .route(
            "/system/notify-message/get-unread-list",
            get(get_unread_list),
        )
        .route(
            "/system/notify-message/get-unread-count",
            // 前端轮询该接口，Java 标注 @ApiAccessLog(enable = false)
            without_access_log(get(get_unread_count)),
        );
    Access::AUTHENTICATED.apply(template.merge(message))
}

// ========== 模板 ==========

#[utoipa::path(post, path = "/admin-api/system/notify-template/create", tag = "管理后台 - 站内信模版", summary = "创建站内信模版", request_body = NotifyTemplateSaveReqVo)]
async fn create_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/notify-template/update", tag = "管理后台 - 站内信模版", summary = "更新站内信模版", request_body = NotifyTemplateSaveReqVo)]
async fn update_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notify-template/delete", tag = "管理后台 - 站内信模版", summary = "删除站内信模版", params(("id" = i64, Query)))]
async fn delete_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-template:delete").await?;
    service::delete_template(&ctx.db, id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/notify-template/delete-list", tag = "管理后台 - 站内信模版", summary = "批量删除站内信模版", params(("ids" = Vec<i64>, Query)))]
async fn delete_template_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:notify-template:delete").await?;
    service::delete_template_list(&ctx.db, &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/notify-template/get", tag = "管理后台 - 站内信模版", summary = "获得站内信模版", params(("id" = i64, Query)))]
async fn get_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<NotifyTemplateRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-template:query").await?;
    let template = service::get_template(&ctx.db, id).await?;
    Ok(CommonResult::success(template.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-template/page",
    tag = "管理后台 - 站内信模版",
    summary = "获得站内信模版分页"
)]
async fn get_template_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyTemplateRespVo>>> {
    let page = params.page_param()?;
    let query = TemplatePageQuery {
        code: params.prop_string("code"),
        name: params.prop_string("name"),
        status: params.prop_i32("status")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:notify-template:query").await?;
    let result = service::get_template_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-template/simple-list",
    tag = "管理后台 - 站内信模版",
    summary = "获得站内信模版精简列表（只包含开启的）"
)]
async fn get_simple_templates(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<NotifyTemplateSimpleRespVo>>> {
    let list = service::get_enabled_templates(&ctx.db).await?;
    let list = list
        .into_iter()
        .map(|t| NotifyTemplateSimpleRespVo {
            id: JsonLong(t.id),
            name: t.name,
            code: t.code,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

/// `userType` 为会员（1）时发给会员，其余都按管理员发送（与 Java 一致）。
#[utoipa::path(post, path = "/admin-api/system/notify-template/send-notify", tag = "管理后台 - 站内信模版", summary = "发送站内信", request_body = NotifyTemplateSendReqVo)]
async fn send_notify(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<NotifyTemplateSendReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let target = if req.user_type == Some(user_type::MEMBER.into()) {
        user_type::MEMBER
    } else {
        user_type::ADMIN
    };
    let id = service::send_single_notify(
        &ctx.db,
        &caller.tenant,
        req.user_id.unwrap_or_default(),
        target,
        req.template_code.as_deref().unwrap_or_default(),
        req.template_params,
    )
    .await?;
    Ok(CommonResult::success(id.map(JsonLong)))
}

// ========== 消息 ==========

#[utoipa::path(get, path = "/admin-api/system/notify-message/get", tag = "管理后台 - 我的站内信", summary = "获得站内信", params(("id" = i64, Query)))]
async fn get_message(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<NotifyMessageRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:notify-message:query").await?;
    let message = service::get_message(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(message.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/page",
    tag = "管理后台 - 我的站内信",
    summary = "获得站内信分页"
)]
async fn get_message_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyMessageRespVo>>> {
    let page = params.page_param()?;
    let query = MessagePageQuery {
        user_id: params.prop_i64("userId")?,
        user_type: params.prop_i32("userType")?,
        template_code: params.prop_string("templateCode"),
        template_type: params.prop_i32("templateType")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:notify-message:query").await?;
    let result = service::get_message_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/my-page",
    tag = "管理后台 - 我的站内信",
    summary = "获得我的站内信分页"
)]
async fn get_my_message_page(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<NotifyMessageRespVo>>> {
    let page = params.page_param()?;
    let result = service::get_my_message_page(
        &ctx.db,
        &caller.tenant,
        caller.user.id,
        page,
        params.prop_bool("readStatus")?,
        params.prop_datetime_range("createTime")?,
    )
    .await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(put, path = "/admin-api/system/notify-message/update-read", tag = "管理后台 - 我的站内信", summary = "标记站内信为已读", params(("ids" = Vec<i64>, Query)))]
async fn update_read(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    // Java `in(id, ids)`：空集合拼出 `IN ()` 报系统异常
    let ids = yudao_framework::db::select_ids(&params.required_long_list("ids")?)?;
    service::update_read(&ctx.db, &caller.tenant, caller.user.id, Some(&ids)).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    put,
    path = "/admin-api/system/notify-message/update-all-read",
    tag = "管理后台 - 我的站内信",
    summary = "标记所有站内信为已读"
)]
async fn update_all_read(State(ctx): State<Ctx>, caller: Caller) -> Result<CommonResult<bool>> {
    service::update_read(&ctx.db, &caller.tenant, caller.user.id, None).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/notify-message/get-unread-list", tag = "管理后台 - 我的站内信", summary = "获取当前用户的最新站内信列表，默认 10 条", params(("size" = Option<i32>, Query)))]
async fn get_unread_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<NotifyMessageRespVo>>> {
    let size = params.prop_i32("size")?.unwrap_or(10).max(0) as u64;
    let list = service::get_unread_list(&ctx.db, &caller.tenant, caller.user.id, size).await?;
    Ok(CommonResult::success(Some(
        list.into_iter().map(Into::into).collect(),
    )))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/notify-message/get-unread-count",
    tag = "管理后台 - 我的站内信",
    summary = "获得当前用户的未读站内信数量"
)]
async fn get_unread_count(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<JsonLong>> {
    let count = service::get_unread_count(&ctx.db, &caller.tenant, caller.user.id).await?;
    Ok(CommonResult::success(Some(JsonLong(count as i64))))
}
