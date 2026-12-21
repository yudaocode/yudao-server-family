//! 访问日志：一行日志的数据与路由级设置（关闭访问日志、操作分类、追加脱敏字段），对应 Java
//! `ApiAccessLogCreateReqDTO` 与 `@ApiAccessLog`。

use axum::Router;
use axum::middleware::map_response;
use axum::response::Response;
use axum::routing::MethodRouter;
use chrono::NaiveDateTime;

/// 响应扩展：本次请求的 `CommonResult` 的 `code` 与 `msg`，由 web 模块写入。
#[derive(Debug, Clone)]
pub struct ResultMeta {
    pub code: i32,
    pub msg: String,
}

/// 响应扩展：本接口不记访问日志（错误日志照记），对应 Java `@ApiAccessLog(enable = false)`。
#[derive(Debug, Clone, Copy)]
pub struct AccessLogDisabled;

/// 给单条路由关闭访问日志，对应 Java `@ApiAccessLog(enable = false)`。
pub fn without_access_log<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
) -> MethodRouter<S> {
    route.layer(map_response(|mut response: Response| async move {
        response.extensions_mut().insert(AccessLogDisabled);
        response
    }))
}

/// 响应扩展：本接口访问日志的操作分类，对应 Java `@ApiAccessLog(operateType = …)`。
#[derive(Debug, Clone, Copy)]
pub struct AccessLogOperateType(pub i16);

/// 给单条路由指定访问日志的操作分类（成功、失败的响应都带上），对应
/// `@ApiAccessLog(operateType = …)`；没有指定时按 HTTP 方法推断。
pub fn with_operate_type<S: Clone + Send + Sync + 'static>(
    route: MethodRouter<S>,
    operate_type: i16,
) -> MethodRouter<S> {
    route.layer(map_response(move |mut response: Response| async move {
        response
            .extensions_mut()
            .insert(AccessLogOperateType(operate_type));
        response
    }))
}

/// 响应扩展：本接口在访问日志与错误日志里额外删除的参数名（查询参数与 JSON 请求体，递归）。
#[derive(Debug, Clone, Copy)]
pub struct AccessLogSanitizeKeys(pub &'static [&'static str]);

/// 给一组路由追加脱敏字段：认证用的一次性验证码、授权码等只在这些接口上有凭据含义，
/// 不能加到全局的 `SANITIZE_KEYS`（`code` 在别的接口是业务编码）。Java 没有对应配置，会原样记录。
///
/// 在 [`crate::security::Access::apply`] 之后调用，使登录、租户校验拒绝的请求同样脱敏。
pub fn with_sanitize_keys<S: Clone + Send + Sync + 'static>(
    router: Router<S>,
    keys: &'static [&'static str],
) -> Router<S> {
    router.route_layer(map_response(move |mut response: Response| async move {
        response
            .extensions_mut()
            .insert(AccessLogSanitizeKeys(keys));
        response
    }))
}

/// 响应扩展：请求已经匹配到处理器（axum 路由模式，含 `/admin-api`、`/app-api` 前缀），对应 Java
/// `ApiAccessLogInterceptor` 已执行、`ApiAccessLogFilter` 能取到 `HandlerMethod`。由
/// [`crate::security::Access::apply`] 在登录与租户过滤之后、切换租户之前写入：过滤器阶段结束的请求（未登录、
/// 租户校验失败）与没有匹配到路由的请求（404、405）没有它，访问日志不带模块、操作名与操作分类。
#[derive(Debug, Clone)]
pub struct HandlerResolved(pub std::sync::Arc<str>);

/// 访问日志的一行，对应 `infra_api_access_log`。
#[derive(Debug, Clone)]
pub struct ApiAccessLog {
    pub trace_id: String,
    pub user_id: i64,
    pub user_type: i16,
    pub tenant_id: i64,
    pub application_name: String,
    pub request_method: String,
    pub request_url: String,
    /// `@ApiAccessLog(requestEnable = false)` 时为 `None`（列为 NULL）。
    pub request_params: Option<String>,
    pub user_ip: String,
    pub user_agent: String,
    /// `@Tag.name`；没有匹配到处理器时为 `None`。
    pub operate_module: Option<String>,
    /// `@Operation.summary`；没有匹配到处理器时为 `None`。
    pub operate_name: Option<String>,
    /// 没有匹配到处理器时为 `None`（不写，取列默认值 0）。
    pub operate_type: Option<i16>,
    pub begin_time: NaiveDateTime,
    pub end_time: NaiveDateTime,
    pub duration: i32,
    pub result_code: i32,
    pub result_msg: String,
}
