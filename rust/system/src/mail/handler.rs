use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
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
            permission(post(create_account), "system:mail-account:create"),
        )
        .route(
            "/system/mail-account/update",
            permission(put(update_account), "system:mail-account:update"),
        )
        .route(
            "/system/mail-account/delete",
            permission(delete(delete_account), "system:mail-account:delete"),
        )
        .route(
            "/system/mail-account/delete-list",
            permission(delete(delete_account_list), "system:mail-account:delete"),
        )
        .route(
            "/system/mail-account/get",
            permission(get(get_account), "system:mail-account:query"),
        )
        .route(
            "/system/mail-account/page",
            permission(get(get_account_page), "system:mail-account:query"),
        )
        .route(
            "/system/mail-account/list-all-simple",
            get(get_simple_accounts),
        )
        .route("/system/mail-account/simple-list", get(get_simple_accounts));
    let template = Router::new()
        .route(
            "/system/mail-template/create",
            permission(post(create_template), "system:mail-template:create"),
        )
        .route(
            "/system/mail-template/update",
            permission(put(update_template), "system:mail-template:update"),
        )
        .route(
            "/system/mail-template/delete",
            permission(delete(delete_template), "system:mail-template:delete"),
        )
        .route(
            "/system/mail-template/delete-list",
            permission(delete(delete_template_list), "system:mail-template:delete"),
        )
        .route(
            "/system/mail-template/get",
            permission(get(get_template), "system:mail-template:query"),
        )
        .route(
            "/system/mail-template/page",
            permission(get(get_template_page), "system:mail-template:query"),
        )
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
            permission(post(send_mail), "system:mail-template:send-mail"),
        );
    let log = Router::new()
        .route(
            "/system/mail-log/page",
            permission(get(get_log_page), "system:mail-log:query"),
        )
        .route(
            "/system/mail-log/get",
            permission(get(get_log), "system:mail-log:query"),
        );
    Access::AUTHENTICATED.apply(account.merge(template).merge(log))
}

// ========== 邮箱账号 ==========

#[utoipa::path(post, path = "/admin-api/system/mail-account/create", tag = "管理后台 - 邮箱账号", summary = "创建邮箱账号", request_body = MailAccountSaveReqVo)]
async fn create_account(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailAccountSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_mail_account(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/mail-account/update", tag = "管理后台 - 邮箱账号", summary = "修改邮箱账号", request_body = MailAccountSaveReqVo)]
async fn update_account(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailAccountSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_mail_account(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-account/delete", tag = "管理后台 - 邮箱账号", summary = "删除邮箱账号", params(("id" = i64, Query)))]
async fn delete_account(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_mail_account(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-account/delete-list", tag = "管理后台 - 邮箱账号", summary = "批量删除邮箱账号", params(("ids" = Vec<i64>, Query)))]
async fn delete_account_list(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_mail_account_list(&ctx.db, &params.required_long_list("ids")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/mail-account/get", tag = "管理后台 - 邮箱账号", summary = "获得邮箱账号", params(("id" = i64, Query)))]
async fn get_account(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailAccountRespVo>> {
    let account = service::get_mail_account(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(account.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-account/page",
    tag = "管理后台 - 邮箱账号",
    summary = "获得邮箱账号分页"
)]
async fn get_account_page(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<MailAccountRespVo>>> {
    let page = params.page_param()?;
    let query = AccountPageQuery {
        mail: params.prop_string("mail"),
        username: params.prop_string("username"),
    };
    let result = service::get_mail_account_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-account/simple-list",
    tag = "管理后台 - 邮箱账号",
    summary = "获得邮箱账号精简列表"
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

#[utoipa::path(post, path = "/admin-api/system/mail-template/create", tag = "管理后台 - 邮件模版", summary = "创建邮件模版", request_body = MailTemplateSaveReqVo)]
async fn create_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_mail_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/mail-template/update", tag = "管理后台 - 邮件模版", summary = "修改邮件模版", request_body = MailTemplateSaveReqVo)]
async fn update_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_mail_template(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-template/delete", tag = "管理后台 - 邮件模版", summary = "删除邮件模版", params(("id" = i64, Query)))]
async fn delete_template(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_mail_template(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/mail-template/delete-list", tag = "管理后台 - 邮件模版", summary = "批量删除邮件模版", params(("ids" = Vec<i64>, Query)))]
async fn delete_template_list(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    service::delete_mail_template_list(&ctx.db, &params.required_long_list("ids")?).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/mail-template/get", tag = "管理后台 - 邮件模版", summary = "获得邮件模版", params(("id" = i64, Query)))]
async fn get_template(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailTemplateRespVo>> {
    let template = service::get_mail_template(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(template.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-template/page",
    tag = "管理后台 - 邮件模版",
    summary = "获得邮件模版分页"
)]
async fn get_template_page(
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
    let result = service::get_mail_template_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/mail-template/simple-list",
    tag = "管理后台 - 邮件模版",
    summary = "获得邮件模版精简列表（只包含开启的）"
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

#[utoipa::path(post, path = "/admin-api/system/mail-template/send-mail", tag = "管理后台 - 邮件模版", summary = "发送邮件", request_body = MailTemplateSendReqVo)]
async fn send_mail(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<MailTemplateSendReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::send_single_mail_to_admin(
        &ctx.db,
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
    summary = "获得邮箱日志分页"
)]
async fn get_log_page(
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
    let result = service::get_mail_log_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(get, path = "/admin-api/system/mail-log/get", tag = "管理后台 - 邮件日志", summary = "获得邮箱日志", params(("id" = i64, Query)))]
async fn get_log(
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<MailLogRespVo>> {
    let log = service::get_mail_log(&ctx.db, params.required_long("id")?).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}
