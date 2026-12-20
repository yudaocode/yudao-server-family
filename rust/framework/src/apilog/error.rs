//! 错误日志：一行日志的数据与系统异常信息，对应 Java `ApiErrorLogCreateReqDTO`。

use chrono::NaiveDateTime;

/// 响应扩展：系统异常的信息，供错误日志使用。
#[derive(Debug, Clone)]
pub struct InternalErrorInfo {
    pub name: String,
    pub message: String,
    pub root_cause: String,
    pub chain: String,
    /// 产生位置（`Error::internal` 的调用处）；未经 `Error::internal` 构造时为空。
    pub site: Option<crate::common::exception::ErrorSite>,
}

/// 错误日志的一行，对应 `infra_api_error_log`。
#[derive(Debug, Clone)]
pub struct ApiErrorLog {
    pub trace_id: String,
    pub user_id: i64,
    pub user_type: i16,
    pub tenant_id: i64,
    pub application_name: String,
    pub request_method: String,
    pub request_url: String,
    pub request_params: String,
    pub user_ip: String,
    pub user_agent: String,
    pub exception_time: NaiveDateTime,
    pub exception_name: String,
    pub exception_message: String,
    pub exception_root_cause_message: String,
    pub exception_stack_trace: String,
    pub exception_class_name: String,
    pub exception_file_name: String,
    pub exception_method_name: String,
    pub exception_line_number: i32,
}
