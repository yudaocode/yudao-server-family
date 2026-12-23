use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, ValidatedJson};

use super::dto::{
    AccountPageQuery, LogPageQuery, MailAccountRespVo, MailAccountSaveReqVo,
    MailAccountSimpleRespVo, MailLogRespVo, MailTemplateRespVo, MailTemplateSaveReqVo,
    MailTemplateSendReqVo, MailTemplateSimpleRespVo, TemplatePageQuery,
};
use super::service;
use crate::Ctx;

pub(crate) fn admin_router() -> Router<Ctx> {
    let account = Router::new()
        .route(
            "/system/mail-account/create",
            post(permission(create_account, "system:mail-account:create")),
        )
        .route(
            "/system/mail-account/update",
            put(permission(update_account, "system:mail-account:update")),
        )
        .route("/system/mail-account/delete", delete(delete_account))
        .route(
            "/system/mail-account/delete-list",
            delete(delete_account_list),
        )
        .route("/system/mail-account/get", get(get_account))
        .route("/system/mail-account/page", get(get_account_page))
        .route(
            "/system/mail-account/list-all-simple",
            get(get_simple_accounts),
        )
        .route("/system/mail-account/simple-list", get(get_simple_accounts));
    let template = Router::new()
        .route(
            "/system/mail-template/create",
            post(permission(create_template, "system:mail-template:create")),
        )
        .route(
            "/system/mail-template/update",
            put(permission(update_template, "system:mail-template:update")),
        )
        .route("/system/mail-template/delete", delete(delete_template))
        .route(
            "/system/mail-template/delete-list",
            delete(delete_template_list),
        )
        .route("/system/mail-template/get", get(get_template))
        .route("/system/mail-template/page", get(get_template_page))
        .route(
            "/system/mail-template/list-all-simple",
            get(get_simple_templates),
        )
        .route(
            "/system/mail-template/simple-list",
            get(get_simple_templates),
        )
        .route(
            "/system/mail-template/send-mail",
            post(permission(send_mail, "system:mail-template:send-mail")),
        );
    let log = Router::new()
        .route("/system/mail-log/page", get(get_log_page))
        .route("/system/mail-log/get", get(get_log));
    Access::AUTHENTICATED.apply(account.merge(template).merge(log))
}

// ========== 邮箱账号 ==========

#[utoipa::path(post, path = "/admin-api/system/mail-account/create", tag = "管理后台 - 邮箱账号", summary = "创建邮箱账号", request_body = MailAccountSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_account(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailAccountSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_mail_account(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/mail-account/update", tag = "管理后台 - 邮箱账号", summary = "修改邮箱账号", request_body = MailAccountSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_account(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailAccountSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_mail_account(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-account/delete", tag = "管理后台 - 邮箱账号", summary = "删除邮箱账号", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_account(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:mail-account:delete").await?;
    service::delete_mail_account(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-account/delete-list", tag = "管理后台 - 邮箱账号", summary = "批量删除邮箱账号", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_account_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:mail-account:delete").await?;
    service::delete_mail_account_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/mail-account/get", tag = "管理后台 - 邮箱账号", summary = "获得邮箱账号", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<MailAccountRespVo>)))]
async fn get_account(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailAccountRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:mail-account:query").await?;
    let account = service::get_mail_account(&ctx.db, id).await?;
    Ok(CommonResult::success(account.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-account/page",
    tag = "管理后台 - 邮箱账号",
    summary = "获得邮箱账号分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("mail" = Option<String>, Query),
        ("username" = Option<String>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<MailAccountRespVo>>))
)]
async fn get_account_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<MailAccountRespVo>>> {
    let page = params.page_param()?;
    let query = AccountPageQuery {
        mail: params.prop_string("mail"),
        username: params.prop_string("username"),
    };
    auth.has_permission("system:mail-account:query").await?;
    let result = service::get_mail_account_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-account/simple-list",
    tag = "管理后台 - 邮箱账号",
    summary = "获得邮箱账号精简列表",
    responses((status = 200, body = CommonResult<Vec<MailAccountSimpleRespVo>>))
)]
async fn get_simple_accounts(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<MailAccountSimpleRespVo>>> {
    let list = service::get_mail_account_list(&ctx.db)
        .await?
        .into_iter()
        .map(|account| MailAccountSimpleRespVo {
            id: JsonLong(account.id),
            mail: account.mail,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

// ========== 邮件模板 ==========

#[utoipa::path(post, path = "/admin-api/system/mail-template/create", tag = "管理后台 - 邮件模版", summary = "创建邮件模版", request_body = MailTemplateSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_mail_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/mail-template/update", tag = "管理后台 - 邮件模版", summary = "修改邮件模版", request_body = MailTemplateSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_mail_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-template/delete", tag = "管理后台 - 邮件模版", summary = "删除邮件模版", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:mail-template:delete").await?;
    service::delete_mail_template(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-template/delete-list", tag = "管理后台 - 邮件模版", summary = "批量删除邮件模版", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:mail-template:delete").await?;
    service::delete_mail_template_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/mail-template/get", tag = "管理后台 - 邮件模版", summary = "获得邮件模版", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<MailTemplateRespVo>)))]
async fn get_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailTemplateRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:mail-template:query").await?;
    let template = service::get_mail_template(&ctx.db, id).await?;
    Ok(CommonResult::success(template.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-template/page",
    tag = "管理后台 - 邮件模版",
    summary = "获得邮件模版分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("name" = Option<String>, Query),
        ("accountId" = Option<i64>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<MailTemplateRespVo>>))
)]
async fn get_template_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<MailTemplateRespVo>>> {
    let page = params.page_param()?;
    let query = TemplatePageQuery {
        status: params.prop_i32("status")?,
        code: params.prop_string("code"),
        name: params.prop_string("name"),
        account_id: params.prop_i64("accountId")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("system:mail-template:query").await?;
    let result = service::get_mail_template_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-template/simple-list",
    tag = "管理后台 - 邮件模版",
    summary = "获得邮件模版精简列表（只包含开启的）",
    responses((status = 200, body = CommonResult<Vec<MailTemplateSimpleRespVo>>))
)]
async fn get_simple_templates(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<MailTemplateSimpleRespVo>>> {
    let list = service::get_enabled_mail_templates(&ctx.db)
        .await?
        .into_iter()
        .map(|template| MailTemplateSimpleRespVo {
            id: JsonLong(template.id),
            name: template.name,
            code: template.code,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

#[utoipa::path(post, path = "/admin-api/system/mail-template/send-mail", tag = "管理后台 - 邮件模版", summary = "发送邮件", request_body = MailTemplateSendReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn send_mail(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSendReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::send_single_mail_to_admin(
        &ctx.db,
        &ctx.mail_events,
        &caller.tenant,
        caller.operator(),
        caller.user.id,
        req,
    )
    .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

// ========== 邮件日志 ==========

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-log/page",
    tag = "管理后台 - 邮件日志",
    summary = "获得邮箱日志分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("toMail" = Option<String>, Query),
        ("accountId" = Option<i64>, Query),
        ("templateId" = Option<i64>, Query),
        ("sendStatus" = Option<i32>, Query),
        ("sendTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<MailLogRespVo>>))
)]
async fn get_log_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<MailLogRespVo>>> {
    let page = params.page_param()?;
    let query = LogPageQuery {
        user_id: params.prop_i64("userId")?,
        user_type: params.prop_i32("userType")?,
        to_mail: params.prop_string("toMail"),
        account_id: params.prop_i64("accountId")?,
        template_id: params.prop_i64("templateId")?,
        send_status: params.prop_i32("sendStatus")?,
        send_time: params.prop_datetime_range("sendTime")?,
    };
    auth.has_permission("system:mail-log:query").await?;
    let result = service::get_mail_log_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(get, path = "/admin-api/system/mail-log/get", tag = "管理后台 - 邮件日志", summary = "获得邮箱日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<MailLogRespVo>)))]
async fn get_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:mail-log:query").await?;
    let log = service::get_mail_log(&ctx.db, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}
