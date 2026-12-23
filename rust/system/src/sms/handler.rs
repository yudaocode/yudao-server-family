use axum::Router;
use axum::extract::State;
use axum::routing::{delete, get, post, put};
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{RequestParams, TextBody, ValidatedJson};

use super::dto::{
    ChannelPageQuery, LogPageQuery, SmsChannelRespVo, SmsChannelSaveReqVo, SmsChannelSimpleRespVo,
    SmsLogRespVo, SmsTemplateRespVo, SmsTemplateSaveReqVo, SmsTemplateSendReqVo,
    SmsTemplateSimpleRespVo, TemplatePageQuery,
};
use super::service;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::enums::dict_types;
use crate::enums::sms_channel;

const SMS_CHANNEL_CODE_DICT: &str = "system_sms_channel_code";
const SMS_TEMPLATE_TYPE_DICT: &str = "system_sms_template_type";
const SMS_SEND_STATUS_DICT: &str = "system_sms_send_status";
const SMS_RECEIVE_STATUS_DICT: &str = "system_sms_receive_status";
const USER_TYPE_DICT: &str = "user_type";

pub(crate) fn admin_router() -> Router<Ctx> {
    let channel = Router::new()
        .route(
            "/system/sms-channel/create",
            post(permission(create_channel, "system:sms-channel:create")),
        )
        .route(
            "/system/sms-channel/update",
            put(permission(update_channel, "system:sms-channel:update")),
        )
        .route("/system/sms-channel/delete", delete(delete_channel))
        .route(
            "/system/sms-channel/delete-list",
            delete(delete_channel_list),
        )
        .route("/system/sms-channel/get", get(get_channel))
        .route("/system/sms-channel/page", get(get_channel_page))
        .route(
            "/system/sms-channel/list-all-simple",
            get(get_simple_channels),
        )
        .route("/system/sms-channel/simple-list", get(get_simple_channels));
    let template = Router::new()
        .route(
            "/system/sms-template/create",
            post(permission(create_template, "system:sms-template:create")),
        )
        .route(
            "/system/sms-template/update",
            put(permission(update_template, "system:sms-template:update")),
        )
        .route("/system/sms-template/delete", delete(delete_template))
        .route(
            "/system/sms-template/delete-list",
            delete(delete_template_list),
        )
        .route("/system/sms-template/get", get(get_template))
        .route("/system/sms-template/page", get(get_template_page))
        .route(
            "/system/sms-template/list-all-simple",
            get(get_simple_templates),
        )
        .route(
            "/system/sms-template/simple-list",
            get(get_simple_templates),
        )
        .route(
            "/system/sms-template/export-excel",
            with_operate_type(get(export_templates), operate_type::EXPORT),
        )
        .route(
            "/system/sms-template/send-sms",
            post(permission(send_sms, "system:sms-template:send-sms")),
        );
    let log = Router::new()
        .route("/system/sms-log/page", get(get_log_page))
        .route("/system/sms-log/get", get(get_log))
        .route(
            "/system/sms-log/export-excel",
            with_operate_type(get(export_logs), operate_type::EXPORT),
        );
    // Java `SmsCallbackController`：`@PermitAll` + `@TenantIgnore`
    let callback = Access::PERMIT_ALL_TENANT_IGNORE.apply(
        Router::new()
            .route("/system/sms/callback/aliyun", post(receive_aliyun))
            .route("/system/sms/callback/tencent", post(receive_tencent))
            .route("/system/sms/callback/huawei", post(receive_huawei))
            .route("/system/sms/callback/qiniu", post(receive_qiniu)),
    );
    Access::AUTHENTICATED
        .apply(channel.merge(template).merge(log))
        .merge(callback)
}

// ========== 短信渠道 ==========

#[utoipa::path(post, path = "/admin-api/system/sms-channel/create", tag = "管理后台 - 短信渠道", summary = "创建短信渠道", request_body = SmsChannelSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_channel(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SmsChannelSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_sms_channel(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/sms-channel/update", tag = "管理后台 - 短信渠道", summary = "更新短信渠道", request_body = SmsChannelSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_channel(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SmsChannelSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_sms_channel(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/sms-channel/delete", tag = "管理后台 - 短信渠道", summary = "删除短信渠道", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_channel(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:sms-channel:delete").await?;
    service::delete_sms_channel(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/sms-channel/delete-list", tag = "管理后台 - 短信渠道", summary = "批量删除短信渠道", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_channel_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:sms-channel:delete").await?;
    service::delete_sms_channel_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/sms-channel/get", tag = "管理后台 - 短信渠道", summary = "获得短信渠道", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<SmsChannelRespVo>)))]
async fn get_channel(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<SmsChannelRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:sms-channel:query").await?;
    let channel = service::get_sms_channel(&ctx.db, id).await?;
    Ok(CommonResult::success(channel.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/sms-channel/page",
    tag = "管理后台 - 短信渠道",
    summary = "获得短信渠道分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("signature" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<SmsChannelRespVo>>))
)]
async fn get_channel_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<SmsChannelRespVo>>> {
    let page = params.page_param()?;
    let query = ChannelPageQuery {
        status: params.prop_i32("status")?,
        signature: params.prop_string("signature"),
        create_time: params.prop_datetime_range_format_first("createTime")?,
    };
    auth.has_permission("system:sms-channel:query").await?;
    let result = service::get_sms_channel_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/sms-channel/simple-list",
    tag = "管理后台 - 短信渠道",
    summary = "获得短信渠道精简列表（包含被禁用的）",
    responses((status = 200, body = CommonResult<Vec<SmsChannelSimpleRespVo>>))
)]
async fn get_simple_channels(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<SmsChannelSimpleRespVo>>> {
    let list = service::get_sms_channel_list(&ctx.db)
        .await?
        .into_iter()
        .map(|channel| SmsChannelSimpleRespVo {
            id: JsonLong(channel.id),
            signature: channel.signature,
            code: channel.code,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

// ========== 短信模板 ==========

#[utoipa::path(post, path = "/admin-api/system/sms-template/create", tag = "管理后台 - 短信模板", summary = "创建短信模板", request_body = SmsTemplateSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SmsTemplateSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_sms_template(&ctx.db, &ctx.sms_http, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/sms-template/update", tag = "管理后台 - 短信模板", summary = "更新短信模板", request_body = SmsTemplateSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_template(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SmsTemplateSaveReqVo>,
) -> Result<CommonResult<bool>> {
    service::update_sms_template(&ctx.db, &ctx.sms_http, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/sms-template/delete", tag = "管理后台 - 短信模板", summary = "删除短信模板", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:sms-template:delete").await?;
    service::delete_sms_template(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/sms-template/delete-list", tag = "管理后台 - 短信模板", summary = "批量删除短信模板", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_template_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:sms-template:delete").await?;
    service::delete_sms_template_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/system/sms-template/get", tag = "管理后台 - 短信模板", summary = "获得短信模板", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<SmsTemplateRespVo>)))]
async fn get_template(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<SmsTemplateRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:sms-template:query").await?;
    let template = service::get_sms_template(&ctx.db, id).await?;
    Ok(CommonResult::success(template.map(Into::into)))
}

fn template_page_query(params: &RequestParams) -> Result<TemplatePageQuery> {
    Ok(TemplatePageQuery {
        r#type: params.prop_i32("type")?,
        status: params.prop_i32("status")?,
        code: params.prop_string("code"),
        content: params.prop_string("content"),
        api_template_id: params.prop_string("apiTemplateId"),
        channel_id: params.prop_i64("channelId")?,
        create_time: params.prop_datetime_range_format_first("createTime")?,
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/system/sms-template/page",
    tag = "管理后台 - 短信模板",
    summary = "获得短信模板分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("type" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("content" = Option<String>, Query),
        ("apiTemplateId" = Option<String>, Query),
        ("channelId" = Option<i64>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<SmsTemplateRespVo>>))
)]
async fn get_template_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<SmsTemplateRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("system:sms-template:query").await?;
    let result =
        service::get_sms_template_page(&ctx.db, page, template_page_query(&params)?).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(
    get,
    path = "/admin-api/system/sms-template/simple-list",
    tag = "管理后台 - 短信模板",
    summary = "获得短信模板精简列表（只包含开启的）",
    responses((status = 200, body = CommonResult<Vec<SmsTemplateSimpleRespVo>>))
)]
async fn get_simple_templates(
    State(ctx): State<Ctx>,
) -> Result<CommonResult<Vec<SmsTemplateSimpleRespVo>>> {
    let list = service::get_enabled_sms_templates(&ctx.db)
        .await?
        .into_iter()
        .map(|template| SmsTemplateSimpleRespVo {
            id: JsonLong(template.id),
            name: template.name,
            code: template.code,
        })
        .collect();
    Ok(CommonResult::success(Some(list)))
}

/// Java `SmsTemplateRespVO` 的导出列。第二列表头写作「短信签名」，内容实际是短信类型的字典标签（Java 现状）。
#[utoipa::path(
    get,
    path = "/admin-api/system/sms-template/export-excel",
    tag = "管理后台 - 短信模板",
    summary = "导出短信模板 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("type" = Option<i32>, Query),
        ("status" = Option<i32>, Query),
        ("code" = Option<String>, Query),
        ("content" = Option<String>, Query),
        ("apiTemplateId" = Option<String>, Query),
        ("channelId" = Option<i64>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_templates(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("system:sms-template:export").await?;
    let list = service::get_sms_template_page(&ctx.db, page, template_page_query(&params)?)
        .await?
        .list;
    let dict = load_dict_table(
        &ctx.db,
        &[
            SMS_TEMPLATE_TYPE_DICT,
            dict_types::COMMON_STATUS,
            SMS_CHANNEL_CODE_DICT,
        ],
    )
    .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "编号",
            "短信签名",
            "开启状态",
            "模板编码",
            "模板名称",
            "模板内容",
            "备注",
            "短信 API 的模板编号",
            "短信渠道编号",
            "短信渠道编码",
            "创建时间",
        ],
    );
    for template in list {
        sheet.push(excel_row![
            template.id,
            dict.cell(SMS_TEMPLATE_TYPE_DICT, Some(template.r#type)),
            dict.cell(dict_types::COMMON_STATUS, Some(template.status)),
            template.code,
            template.name,
            template.content,
            template.remark,
            template.api_template_id,
            template.channel_id,
            dict.cell(SMS_CHANNEL_CODE_DICT, Some(template.channel_code)),
            template.create_time,
        ]);
    }
    ExcelFile::write("短信模板.xls", sheet).await
}

/// Java `SmsTemplateController#sendSms` → `sendSingleSmsToAdmin(mobile, userId = null, ..)`：
/// 用户类型记为管理员，用户编号为空。
#[utoipa::path(post, path = "/admin-api/system/sms-template/send-sms", tag = "管理后台 - 短信模板", summary = "发送短信", request_body = SmsTemplateSendReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn send_sms(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<SmsTemplateSendReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::send_single_sms(
        &ctx,
        caller.operator(),
        req.mobile.as_deref(),
        None,
        Some(user_type::ADMIN),
        req.template_code.as_deref().unwrap_or_default(),
        req.template_params.as_ref(),
        None,
    )
    .await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

// ========== 短信日志 ==========

fn log_page_query(params: &RequestParams) -> Result<LogPageQuery> {
    Ok(LogPageQuery {
        channel_id: params.prop_i64("channelId")?,
        template_id: params.prop_i64("templateId")?,
        mobile: params.prop_string("mobile"),
        send_status: params.prop_i32("sendStatus")?,
        send_time: params.prop_datetime_range_format_first("sendTime")?,
        receive_status: params.prop_i32("receiveStatus")?,
        receive_time: params.prop_datetime_range_format_first("receiveTime")?,
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/system/sms-log/page",
    tag = "管理后台 - 短信日志",
    summary = "获得短信日志分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("channelId" = Option<i64>, Query),
        ("templateId" = Option<i64>, Query),
        ("mobile" = Option<String>, Query),
        ("sendStatus" = Option<i32>, Query),
        ("sendTime" = Option<Vec<String>>, Query),
        ("receiveStatus" = Option<i32>, Query),
        ("receiveTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<SmsLogRespVo>>))
)]
async fn get_log_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<SmsLogRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("system:sms-log:query").await?;
    let result = service::get_sms_log_page(&ctx.db, page, log_page_query(&params)?).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

#[utoipa::path(get, path = "/admin-api/system/sms-log/get", tag = "管理后台 - 短信日志", summary = "获得短信日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<SmsLogRespVo>)))]
async fn get_log(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<CommonResult<SmsLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:sms-log:query").await?;
    let log = service::get_sms_log(&ctx.db, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}

/// Java `SmsLogRespVO` 的全部字段；字典列写标签，短信参数写 JSON 文本。
#[utoipa::path(
    get,
    path = "/admin-api/system/sms-log/export-excel",
    tag = "管理后台 - 短信日志",
    summary = "导出短信日志 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("channelId" = Option<i64>, Query),
        ("templateId" = Option<i64>, Query),
        ("mobile" = Option<String>, Query),
        ("sendStatus" = Option<i32>, Query),
        ("sendTime" = Option<Vec<String>>, Query),
        ("receiveStatus" = Option<i32>, Query),
        ("receiveTime" = Option<Vec<String>>, Query)
    )
)]
async fn export_logs(
    auth: Authorize,
    State(ctx): State<Ctx>,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("system:sms-log:export").await?;
    let list = service::get_sms_log_page(&ctx.db, page, log_page_query(&params)?)
        .await?
        .list;
    let dict = load_dict_table(
        &ctx.db,
        &[
            SMS_TEMPLATE_TYPE_DICT,
            USER_TYPE_DICT,
            SMS_SEND_STATUS_DICT,
            SMS_RECEIVE_STATUS_DICT,
        ],
    )
    .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "编号",
            "短信渠道编号",
            "短信渠道编码",
            "模板编号",
            "模板编码",
            "短信类型",
            "短信内容",
            "短信参数",
            "短信 API 的模板编号",
            "手机号",
            "用户编号",
            "用户类型",
            "发送状态",
            "发送时间",
            "短信 API 发送结果的编码",
            "短信 API 发送失败的提示",
            "短信 API 发送返回的唯一请求 ID",
            "短信 API 发送返回的序号",
            "接收状态",
            "接收时间",
            "API 接收结果的编码",
            "API 接收结果的说明",
            "创建时间",
        ],
    );
    for log in list {
        let params = serde_json::from_str::<serde_json::Value>(&log.template_params)
            .map(|value| value.to_string())
            .unwrap_or(log.template_params);
        sheet.push(excel_row![
            log.id,
            log.channel_id,
            log.channel_code,
            log.template_id,
            log.template_code,
            dict.cell(SMS_TEMPLATE_TYPE_DICT, Some(log.template_type)),
            log.template_content,
            params,
            log.api_template_id,
            log.mobile,
            log.user_id,
            dict.cell(USER_TYPE_DICT, log.user_type),
            dict.cell(SMS_SEND_STATUS_DICT, Some(log.send_status)),
            log.send_time,
            log.api_send_code,
            log.api_send_msg,
            log.api_request_id,
            log.api_serial_no,
            dict.cell(SMS_RECEIVE_STATUS_DICT, Some(log.receive_status)),
            log.receive_time,
            log.api_receive_code,
            log.api_receive_msg,
            log.create_time,
        ]);
    }
    ExcelFile::write("短信日志.xls", sheet).await
}

// ========== 渠道回调 ==========

async fn receive(ctx: &Ctx, channel: &str, body: &str) -> Result<CommonResult<bool>> {
    service::receive_sms_status(&ctx.db, &ctx.redis, channel, body).await?;
    Ok(CommonResult::success(Some(true)))
}

/// Java `ServletUtils.getBody(request)`：空请求体交给解析（报文不合法，系统异常）。
#[utoipa::path(post, path = "/admin-api/system/sms/callback/aliyun", tag = "管理后台 - 短信回调", summary = "阿里云短信的回调", request_body = String, security(()), responses((status = 200, body = CommonResult<bool>)))]
async fn receive_aliyun(State(ctx): State<Ctx>, body: TextBody) -> Result<CommonResult<bool>> {
    receive(&ctx, sms_channel::ALIYUN, body.servlet_body()).await
}

#[utoipa::path(post, path = "/admin-api/system/sms/callback/tencent", tag = "管理后台 - 短信回调", summary = "腾讯云短信的回调", request_body = String, security(()), responses((status = 200, body = CommonResult<bool>)))]
async fn receive_tencent(State(ctx): State<Ctx>, body: TextBody) -> Result<CommonResult<bool>> {
    receive(&ctx, sms_channel::TENCENT, body.servlet_body()).await
}

/// Java `@RequestBody String`：空请求体报 400。
#[utoipa::path(post, path = "/admin-api/system/sms/callback/huawei", tag = "管理后台 - 短信回调", summary = "华为云短信的回调", request_body = String, security(()), responses((status = 200, body = CommonResult<bool>)))]
async fn receive_huawei(State(ctx): State<Ctx>, body: TextBody) -> Result<CommonResult<bool>> {
    receive(&ctx, sms_channel::HUAWEI, &body.required()?).await
}

#[utoipa::path(post, path = "/admin-api/system/sms/callback/qiniu", tag = "管理后台 - 短信回调", summary = "七牛云短信的回调", request_body = String, security(()), responses((status = 200, body = CommonResult<bool>)))]
async fn receive_qiniu(State(ctx): State<Ctx>, body: TextBody) -> Result<CommonResult<bool>> {
    receive(&ctx, sms_channel::QINIU, &body.required()?).await
}
