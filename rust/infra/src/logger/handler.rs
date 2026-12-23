use axum::Router;
use axum::extract::State;
use axum::routing::{get, put};
use serde::Serialize;
use yudao_framework::Result;
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller};
use yudao_framework::web::{RequestParams, ServletParams};

use super::writer::{self, AccessLogPageQuery, ErrorLogPageQuery};
use crate::InfraCtx;
use crate::entity::{api_access_log, api_error_log};
use crate::enums::dict_types;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route("/infra/api-access-log/page", get(get_access_log_page))
            .route("/infra/api-access-log/get", get(get_access_log))
            .route("/infra/api-error-log/page", get(get_error_log_page))
            .route("/infra/api-error-log/get", get(get_error_log))
            .route(
                "/infra/api-access-log/export-excel",
                with_operate_type(get(export_access_log), operate_type::EXPORT),
            )
            .route(
                "/infra/api-error-log/export-excel",
                with_operate_type(get(export_error_log), operate_type::EXPORT),
            )
            .route(
                "/infra/api-error-log/update-status",
                put(update_error_log_status),
            ),
    )
}

/// Java `ApiAccessLogRespVO`。
#[derive(Debug, Serialize, utoipa::ToSchema)]
#[serde(rename_all = "camelCase")]
struct ApiAccessLogRespVo {
    id: JsonLong,
    trace_id: String,
    user_id: JsonLong,
    user_type: i32,
    application_name: String,
    request_method: String,
    request_url: String,
    request_params: Option<String>,
    response_body: Option<String>,
    user_ip: String,
    user_agent: String,
    operate_module: Option<String>,
    operate_name: Option<String>,
    operate_type: Option<i32>,
    begin_time: JsonDateTime,
    end_time: JsonDateTime,
    duration: i32,
    result_code: i32,
    result_msg: Option<String>,
    create_time: JsonDateTime,
}

impl From<api_access_log::Model> for ApiAccessLogRespVo {
    fn from(m: api_access_log::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            trace_id: m.trace_id,
            user_id: JsonLong(m.user_id),
            user_type: m.user_type.into(),
            application_name: m.application_name,
            request_method: m.request_method,
            request_url: m.request_url,
            request_params: m.request_params,
            response_body: m.response_body,
            user_ip: m.user_ip,
            user_agent: m.user_agent,
            operate_module: m.operate_module,
            operate_name: m.operate_name,
            operate_type: m.operate_type.map(Into::into),
            begin_time: JsonDateTime(m.begin_time),
            end_time: JsonDateTime(m.end_time),
            duration: m.duration,
            result_code: m.result_code,
            result_msg: m.result_msg,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

/// Java `ApiErrorLogRespVO`。
#[derive(Debug, Serialize, utoipa::ToSchema)]
#[serde(rename_all = "camelCase")]
struct ApiErrorLogRespVo {
    id: JsonLong,
    trace_id: String,
    user_id: JsonLong,
    user_type: i32,
    application_name: String,
    request_method: String,
    request_url: String,
    request_params: String,
    user_ip: String,
    user_agent: String,
    exception_time: JsonDateTime,
    exception_name: String,
    exception_message: String,
    exception_root_cause_message: String,
    exception_stack_trace: String,
    exception_class_name: String,
    exception_file_name: String,
    exception_method_name: String,
    exception_line_number: i32,
    process_status: i32,
    process_time: Option<JsonDateTime>,
    process_user_id: Option<i32>,
    create_time: JsonDateTime,
}

impl From<api_error_log::Model> for ApiErrorLogRespVo {
    fn from(m: api_error_log::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            trace_id: m.trace_id,
            user_id: JsonLong(m.user_id),
            user_type: m.user_type.into(),
            application_name: m.application_name,
            request_method: m.request_method,
            request_url: m.request_url,
            request_params: m.request_params,
            user_ip: m.user_ip,
            user_agent: m.user_agent,
            exception_time: JsonDateTime(m.exception_time),
            exception_name: m.exception_name,
            exception_message: m.exception_message,
            exception_root_cause_message: m.exception_root_cause_message,
            exception_stack_trace: m.exception_stack_trace,
            exception_class_name: m.exception_class_name,
            exception_file_name: m.exception_file_name,
            exception_method_name: m.exception_method_name,
            exception_line_number: m.exception_line_number,
            process_status: m.process_status.into(),
            process_time: m.process_time.map(JsonDateTime),
            process_user_id: m.process_user_id,
            create_time: JsonDateTime(m.create_time),
        }
    }
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/api-access-log/page",
    tag = "管理后台 - API 访问日志",
    summary = "获得API 访问日志分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("applicationName" = Option<String>, Query),
        ("requestUrl" = Option<String>, Query),
        ("beginTime" = Option<Vec<String>>, Query),
        ("duration" = Option<i32>, Query),
        ("resultCode" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<ApiAccessLogRespVo>>))
)]
async fn get_access_log_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<ApiAccessLogRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("infra:api-access-log:query").await?;
    let query = access_log_page_query(&params)?;
    let result = writer::get_api_access_log_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

fn access_log_page_query(params: &RequestParams) -> Result<AccessLogPageQuery> {
    Ok(AccessLogPageQuery {
        user_id: params.prop_i64("userId")?,
        user_type: params.prop_i32("userType")?,
        application_name: params.prop_string("applicationName"),
        request_url: params.prop_string("requestUrl"),
        begin_time: params.prop_datetime_range("beginTime")?,
        duration: params.prop_i32("duration")?,
        result_code: params.prop_i32("resultCode")?,
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/api-access-log/export-excel",
    tag = "管理后台 - API 访问日志",
    summary = "导出API 访问日志 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("applicationName" = Option<String>, Query),
        ("requestUrl" = Option<String>, Query),
        ("beginTime" = Option<Vec<String>>, Query),
        ("duration" = Option<i32>, Query),
        ("resultCode" = Option<i32>, Query)
    )
)]
async fn export_access_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("infra:api-access-log:export").await?;
    let query = access_log_page_query(&params)?;
    let list = writer::get_api_access_log_page(&ctx.db, &caller.tenant, page, query)
        .await?
        .list;
    let dict = ctx
        .dict_table(&[dict_types::USER_TYPE, dict_types::OPERATE_TYPE])
        .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "日志主键",
            "链路追踪编号",
            "用户编号",
            "用户类型",
            "应用名",
            "请求方法名",
            "请求地址",
            "请求参数",
            "响应结果",
            "用户 IP",
            "浏览器 UA",
            "操作模块",
            "操作名",
            "操作分类",
            "开始请求时间",
            "结束请求时间",
            "执行时长",
            "结果码",
            "结果提示",
        ],
    );
    for log in list {
        sheet.push(excel_row![
            log.id,
            log.trace_id,
            log.user_id,
            dict.cell(dict_types::USER_TYPE, Some(log.user_type)),
            log.application_name,
            log.request_method,
            log.request_url,
            log.request_params,
            log.response_body,
            log.user_ip,
            log.user_agent,
            log.operate_module,
            log.operate_name,
            dict.cell(dict_types::OPERATE_TYPE, log.operate_type),
            log.begin_time,
            log.end_time,
            log.duration,
            log.result_code,
            log.result_msg,
        ]);
    }
    ExcelFile::write("API 访问日志.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/infra/api-access-log/get", tag = "管理后台 - API 访问日志", summary = "获得API 访问日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<ApiAccessLogRespVo>)))]
async fn get_access_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<ApiAccessLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:api-access-log:query").await?;
    let log = writer::get_api_access_log(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/api-error-log/page",
    tag = "管理后台 - API 错误日志",
    summary = "获得 API 错误日志分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("applicationName" = Option<String>, Query),
        ("requestUrl" = Option<String>, Query),
        ("exceptionTime" = Option<Vec<String>>, Query),
        ("processStatus" = Option<i32>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<ApiErrorLogRespVo>>))
)]
async fn get_error_log_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<ApiErrorLogRespVo>>> {
    let page = params.page_param()?;
    auth.has_permission("infra:api-error-log:query").await?;
    let query = error_log_page_query(&params)?;
    let result = writer::get_api_error_log_page(&ctx.db, &caller.tenant, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

fn error_log_page_query(params: &RequestParams) -> Result<ErrorLogPageQuery> {
    Ok(ErrorLogPageQuery {
        user_id: params.prop_i64("userId")?,
        user_type: params.prop_i32("userType")?,
        application_name: params.prop_string("applicationName"),
        request_url: params.prop_string("requestUrl"),
        exception_time: params.prop_datetime_range_format_first("exceptionTime")?,
        process_status: params.prop_i32("processStatus")?,
    })
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/api-error-log/export-excel",
    tag = "管理后台 - API 错误日志",
    summary = "导出 API 错误日志 Excel",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("userId" = Option<i64>, Query),
        ("userType" = Option<i32>, Query),
        ("applicationName" = Option<String>, Query),
        ("requestUrl" = Option<String>, Query),
        ("exceptionTime" = Option<Vec<String>>, Query),
        ("processStatus" = Option<i32>, Query)
    )
)]
async fn export_error_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let page = params.page_param()?.without_paging();
    auth.has_permission("infra:api-error-log:export").await?;
    let query = error_log_page_query(&params)?;
    let list = writer::get_api_error_log_page(&ctx.db, &caller.tenant, page, query)
        .await?
        .list;
    let dict = ctx
        .dict_table(&[
            dict_types::USER_TYPE,
            dict_types::API_ERROR_LOG_PROCESS_STATUS,
        ])
        .await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "编号",
            "链路追踪编号",
            "用户编号",
            "用户类型",
            "应用名",
            "请求方法名",
            "请求地址",
            "请求参数",
            "用户 IP",
            "浏览器 UA",
            "异常发生时间",
            "异常名",
            "异常导致的消息",
            "异常导致的根消息",
            "异常的栈轨迹",
            "异常发生的类全名",
            "异常发生的类文件",
            "异常发生的方法名",
            "异常发生的方法所在行",
            "处理状态",
            "处理时间",
            "处理用户编号",
            "创建时间",
        ],
    );
    for log in list {
        sheet.push(excel_row![
            log.id,
            log.trace_id,
            log.user_id,
            dict.cell(dict_types::USER_TYPE, Some(log.user_type)),
            log.application_name,
            log.request_method,
            log.request_url,
            log.request_params,
            log.user_ip,
            log.user_agent,
            log.exception_time,
            log.exception_name,
            log.exception_message,
            log.exception_root_cause_message,
            log.exception_stack_trace,
            log.exception_class_name,
            log.exception_file_name,
            log.exception_method_name,
            log.exception_line_number,
            dict.cell(
                dict_types::API_ERROR_LOG_PROCESS_STATUS,
                Some(log.process_status)
            ),
            log.process_time,
            log.process_user_id,
            log.create_time,
        ]);
    }
    ExcelFile::write("API 错误日志.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/infra/api-error-log/get", tag = "管理后台 - API 错误日志", summary = "获得 API 错误日志", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<ApiErrorLogRespVo>)))]
async fn get_error_log(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<ApiErrorLogRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:api-error-log:query").await?;
    let log = writer::get_api_error_log(&ctx.db, &caller.tenant, id).await?;
    Ok(CommonResult::success(log.map(Into::into)))
}

#[utoipa::path(put, path = "/admin-api/infra/api-error-log/update-status", tag = "管理后台 - API 错误日志", summary = "更新 API 错误日志的状态", params(("id" = i64, Query), ("processStatus" = i32, Query)), responses((status = 200, body = CommonResult<bool>)))]
/// Spring Boot 默认的 `FormContentFilter` 把 PUT 的表单体合入请求参数（查询串的值在前）。
async fn update_error_log_status(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ServletParams(params): ServletParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    let status = params.required_int("processStatus")?;
    auth.has_permission("infra:api-error-log:update-status")
        .await?;
    writer::update_api_error_log_process(&ctx.db, &caller.tenant, id, status, caller.user.id)
        .await?;
    Ok(CommonResult::success(Some(true)))
}
