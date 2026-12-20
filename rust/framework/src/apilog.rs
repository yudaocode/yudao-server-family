//! API 访问日志与错误日志，对应 Java `ApiAccessLogFilter` 与 `GlobalExceptionHandler#createExceptionLog`。
//!
//! 中间件放在认证层外面，只处理 `/admin-api`、`/app-api` 开头的请求。写入由 infra 实现
//! [`ApiLogWriter`]，server 注入；写入异步执行（Java `@Async`），失败只记日志。
//!
//! 请求体只旁路复制、不预读：处理器读到的字节流与未挂日志时完全相同（大小限制、读取错误都由处理器
//! 自己的提取器处理），日志只复制 JSON 与 `application/x-www-form-urlencoded` 请求体的前
//! [`MAX_BODY_BYTES`] 字节。JSON 记入 `body`；表单字段排在查询参数之后并入 `query`（Java
//! `ServletUtils.getParamMap` 取 `getParameterMap`，POST 由容器解析表单，PUT/PATCH/DELETE 经 Spring
//! `FormContentFilter` 合并）。超过上限、读取失败或处理器没有读请求体时，日志的 `body` 为 null、`query`
//! 不含表单字段。查询参数与表单字段经同一份脱敏（[`SANITIZE_KEYS`] 与路由追加的字段，含方括号别名）。
//!
//! 与 Java 的差异（见 rust/DIFF.md）：
//! - `operate_module`、`operate_name` 为空（Java 取 `@Tag`/`@Operation`）；`operate_type` 按 HTTP 方法推断，
//!   路由用 [`with_operate_type`] 显式指定时（如导出 [`OPERATE_TYPE_EXPORT`]）取指定值。
//! - 错误日志的异常类名、文件、方法、行号和堆栈取不到，写错误类型名和错误链。
//! - 处理器之前就被拒绝的请求（未登录、无权限）没有读请求体，日志 `body` 为 null、`query` 不含表单字段；
//!   Java `CacheRequestBodyFilter` 先缓存了全部正文，表单参数在过滤器里就能取到。
//! - 认证接口用 [`with_sanitize_keys`] 追加删除一次性验证码、社交授权码等字段，Java 原样记录。
//! - [`SANITIZE_KEYS`] 多一个 `accessTokens`（令牌管理批量强制退出的参数），Java 原样记录。

use std::sync::{Arc, Mutex, PoisonError};
use std::time::Instant;

use axum::Router;
use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::Method;
use axum::http::header::CONTENT_TYPE;
use axum::middleware::{Next, map_response};
use axum::response::Response;
use axum::routing::MethodRouter;
use chrono::NaiveDateTime;
use futures_util::StreamExt;
use serde_json::{Map, Value};

use crate::common::exception::Result;
use crate::common::util::time::now;
use crate::security::{BoxFuture, LoginUser, TenantContext};
use crate::web::ClientInfo;

/// 日志复制 JSON 请求体的上限，超过时日志不记录 body（Java 用 `ContentCachingRequestWrapper` 全量缓存）。
const MAX_BODY_BYTES: usize = 1024 * 1024;
const REQUEST_PARAMS_MAX: usize = 8000;
const RESULT_MSG_MAX: usize = 512;

/// 内置脱敏字段，对应 Java `ApiAccessLogFilter#SANITIZE_KEYS`：递归删除这些键。
///
/// 末尾的 `accessTokens` 是 Rust 追加的：`DELETE /system/oauth2-token/delete-list` 的令牌列表。放在日志入口
/// 而不是路由的响应扩展里，认证层、租户校验提前返回时同样删除（路由层没有机会给响应打标记）。
const SANITIZE_KEYS: [&str; 17] = [
    "password",
    "token",
    "accessToken",
    "refreshToken",
    "refresh_token",
    "oldPassword",
    "newPassword",
    "secret",
    "clientSecret",
    "client_secret",
    "apiKey",
    "apiSecret",
    "accessKey",
    "accessSecret",
    "privateKey",
    "privateKeyPassphrase",
    "accessTokens",
];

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

/// Java `OperateTypeEnum.EXPORT`。
pub const OPERATE_TYPE_EXPORT: i16 = 5;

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
/// 不能加到全局的 [`SANITIZE_KEYS`]（`code` 在别的接口是业务编码）。Java 没有对应配置，会原样记录。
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

/// 响应扩展：系统异常的信息，供错误日志使用。
#[derive(Debug, Clone)]
pub struct InternalErrorInfo {
    pub name: String,
    pub message: String,
    pub root_cause: String,
    pub chain: String,
}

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
    pub request_params: String,
    pub user_ip: String,
    pub user_agent: String,
    pub operate_type: Option<i16>,
    pub begin_time: NaiveDateTime,
    pub end_time: NaiveDateTime,
    pub duration: i32,
    pub result_code: i32,
    pub result_msg: String,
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
}

pub trait ApiLogWriter: Send + Sync + 'static {
    fn write_access(&self, log: ApiAccessLog) -> BoxFuture<'_, Result<()>>;
    fn write_error(&self, log: ApiErrorLog) -> BoxFuture<'_, Result<()>>;
}

/// 中间件状态。
#[derive(Clone)]
pub struct ApiLog {
    writer: Arc<dyn ApiLogWriter>,
    /// `yudao.access-log.enable`。错误日志不受它控制。
    access_enable: bool,
    application_name: Arc<str>,
}

impl ApiLog {
    pub fn new(writer: impl ApiLogWriter, access_enable: bool, application_name: &str) -> Self {
        Self {
            writer: Arc::new(writer),
            access_enable,
            application_name: application_name.into(),
        }
    }
}

fn is_api(path: &str) -> bool {
    path.starts_with("/admin-api") || path.starts_with("/app-api")
}

fn operate_type(method: &Method) -> i16 {
    match *method {
        Method::GET => 1,
        Method::POST => 2,
        Method::PUT => 3,
        Method::DELETE => 4,
        _ => 0,
    }
}

/// 递归删除脱敏字段。
fn sanitize(value: &mut Value) {
    match value {
        Value::Object(map) => {
            for key in SANITIZE_KEYS {
                map.remove(key);
            }
            map.values_mut().for_each(sanitize);
        }
        Value::Array(items) => items.iter_mut().for_each(sanitize),
        _ => {}
    }
}

/// 查询参数是否要脱敏：按框架取参语义（[`crate::web::RequestParams`] 在 `name` 缺失时回退读取
/// `name[]`，日期区间读取 `name[0]`、`name[1]`），去掉末尾的方括号下标后与脱敏字段比较。
fn is_sensitive_param(key: &str) -> bool {
    SANITIZE_KEYS.contains(&param_name(key))
}

/// 去掉末尾的方括号下标：`code[]`、`code[0]` → `code`。
fn param_name(key: &str) -> &str {
    let mut name = key;
    while let Some(open) = name.strip_suffix(']').and_then(|inner| inner.rfind('[')) {
        name = &name[..open];
    }
    name
}

/// 递归删除路由追加的脱敏字段（键名按 [`param_name`] 比较）。
fn sanitize_extra(value: &mut Value, keys: &[&str]) {
    match value {
        Value::Object(map) => {
            map.retain(|key, _| !keys.contains(&param_name(key)));
            map.values_mut().for_each(|item| sanitize_extra(item, keys));
        }
        Value::Array(items) => items.iter_mut().for_each(|item| sanitize_extra(item, keys)),
        _ => {}
    }
}

/// 日志的 `query`：查询参数在前、表单字段（处理器读到的 `application/x-www-form-urlencoded` 请求体）在后，
/// 对应 Servlet `getParameterMap` 的顺序。两处都没有参数时为 `None`。
fn param_map(query: &str, form: Option<&[u8]>) -> Option<Value> {
    let form = form.unwrap_or_default();
    if query.is_empty() && form.is_empty() {
        return None;
    }
    let mut map = Map::new();
    for (key, value) in form_urlencoded::parse(query.as_bytes()).chain(form_urlencoded::parse(form))
    {
        if is_sensitive_param(&key) {
            continue;
        }
        // Java `ServletUtils.getParamMap` 同名参数取第一个
        map.entry(key.into_owned())
            .or_insert(Value::String(value.into_owned()));
    }
    let mut value = Value::Object(map);
    sanitize(&mut value);
    Some(value)
}

/// 日志要旁路复制的请求体。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum BodyKind {
    /// `application/json`：记入 `body`。
    Json,
    /// `application/x-www-form-urlencoded`：字段并入 `query`。
    Form,
}

fn body_kind(headers: &axum::http::HeaderMap) -> Option<BodyKind> {
    let content_type = headers.get(CONTENT_TYPE)?.to_str().ok()?;
    if content_type
        .to_ascii_lowercase()
        .starts_with("application/json")
    {
        return Some(BodyKind::Json);
    }
    let mime = content_type.split(';').next().unwrap_or_default().trim();
    mime.eq_ignore_ascii_case("application/x-www-form-urlencoded")
        .then_some(BodyKind::Form)
}

fn body_json(body: &[u8]) -> Option<Value> {
    let mut value: Value = serde_json::from_slice(body).ok()?;
    sanitize(&mut value);
    Some(value)
}

/// 旁路复制到的请求体。
#[derive(Default)]
struct Captured {
    bytes: Vec<u8>,
    /// 超过上限或读取出错：日志不记 body。
    discarded: bool,
}

type Capture = Arc<Mutex<Captured>>;

/// 透传请求体，同时把前 [`MAX_BODY_BYTES`] 字节复制进 `capture`。每个数据块原样交给处理器，
/// 错误也原样传递，复制只影响日志。
fn tee(body: Body, capture: Capture) -> Body {
    let stream = body.into_data_stream().map(move |chunk| {
        let mut captured = capture.lock().unwrap_or_else(PoisonError::into_inner);
        match &chunk {
            Ok(bytes) if !captured.discarded => {
                if captured.bytes.len() + bytes.len() > MAX_BODY_BYTES {
                    captured.discarded = true;
                    captured.bytes = Vec::new();
                } else {
                    captured.bytes.extend_from_slice(bytes);
                }
            }
            Ok(_) => {}
            Err(_) => {
                captured.discarded = true;
                captured.bytes = Vec::new();
            }
        }
        chunk
    });
    Body::from_stream(stream)
}

/// 旁路复制到的完整请求体；超过上限或读取出错时为 `None`，处理器没读时为空。
fn captured_bytes(capture: Option<Capture>) -> Option<Vec<u8>> {
    let capture = capture?;
    let mut captured = capture.lock().unwrap_or_else(PoisonError::into_inner);
    if captured.discarded {
        return None;
    }
    Some(std::mem::take(&mut captured.bytes))
}

#[cfg(test)]
fn captured_json(capture: Option<Capture>) -> Option<Value> {
    body_json(&captured_bytes(capture)?)
}

/// Java `StrUtil.maxLength`：超长时截到 `max - 3` 再加 `...`。
fn max_length(text: String, max: usize) -> String {
    if text.chars().count() <= max {
        return text;
    }
    let mut cut: String = text.chars().take(max - 3).collect();
    cut.push_str("...");
    cut
}

fn to_json_string(value: &Option<Value>) -> Value {
    match value {
        Some(value) => Value::String(value.to_string()),
        None => Value::Null,
    }
}

/// 全局中间件。
pub async fn api_log(State(state): State<ApiLog>, request: Request, next: Next) -> Response {
    let path = request.uri().path().to_owned();
    if !is_api(&path) {
        return next.run(request).await;
    }
    let begin = now();
    let started = Instant::now();
    let method = request.method().clone();
    let query_string = request.uri().query().unwrap_or_default().to_owned();
    let kind = body_kind(request.headers());
    let (mut parts, body) = request.into_parts();
    let client =
        <ClientInfo as axum::extract::FromRequestParts<()>>::from_request_parts(&mut parts, &())
            .await
            .unwrap_or_default();
    let (request, capture) = if kind.is_some() {
        let capture = Capture::default();
        let body = tee(body, capture.clone());
        (Request::from_parts(parts, body), Some(capture))
    } else {
        (Request::from_parts(parts, body), None)
    };
    let response = next.run(request).await;
    let captured = captured_bytes(capture);
    let (form, json) = match kind {
        Some(BodyKind::Form) => (captured, None),
        Some(BodyKind::Json) => (None, captured),
        None => (None, None),
    };
    let mut query = param_map(&query_string, form.as_deref());
    let mut body = json.as_deref().and_then(body_json);
    if let Some(AccessLogSanitizeKeys(keys)) = response.extensions().get().copied() {
        for value in [&mut query, &mut body].into_iter().flatten() {
            sanitize_extra(value, keys);
        }
    }
    let access_enable =
        state.access_enable && response.extensions().get::<AccessLogDisabled>().is_none();
    let user = response.extensions().get::<LoginUser>().cloned();
    let tenant_id = response
        .extensions()
        .get::<TenantContext>()
        .and_then(|context| context.tenant_id)
        .unwrap_or(0);
    let result = response.extensions().get::<ResultMeta>().cloned();
    let explicit_operate_type = response
        .extensions()
        .get::<AccessLogOperateType>()
        .map(|operate_type| operate_type.0);
    let internal = response.extensions().get::<InternalErrorInfo>().cloned();
    let (user_id, user_type) = user
        .as_ref()
        .map(|user| (user.id, user.user_type))
        .unwrap_or((0, 0));
    if let Some(error) = internal {
        let params = serde_json::json!({"query": query, "body": to_json_string(&body)});
        let log = ApiErrorLog {
            trace_id: String::new(),
            user_id,
            user_type,
            tenant_id,
            application_name: state.application_name.to_string(),
            request_method: method.to_string(),
            request_url: path.clone(),
            request_params: max_length(params.to_string(), REQUEST_PARAMS_MAX),
            user_ip: client.ip.clone(),
            user_agent: client.user_agent.clone(),
            exception_time: now(),
            exception_name: error.name,
            exception_message: error.message,
            exception_root_cause_message: error.root_cause,
            exception_stack_trace: error.chain,
        };
        let writer = state.writer.clone();
        tokio::spawn(async move {
            if let Err(error) = writer.write_error(log).await {
                tracing::error!(%error, "写入 API 错误日志失败");
            }
        });
    }
    if access_enable {
        let (result_code, result_msg) = result
            .map(|meta| (meta.code, meta.msg))
            .unwrap_or((0, String::new()));
        let params =
            serde_json::json!({"query": to_json_string(&query), "body": to_json_string(&body)});
        let log = ApiAccessLog {
            trace_id: String::new(),
            user_id,
            user_type,
            tenant_id,
            application_name: state.application_name.to_string(),
            request_method: method.to_string(),
            request_url: path,
            request_params: max_length(params.to_string(), REQUEST_PARAMS_MAX),
            user_ip: client.ip,
            user_agent: client.user_agent,
            operate_type: Some(explicit_operate_type.unwrap_or_else(|| operate_type(&method))),
            begin_time: begin,
            end_time: now(),
            duration: i32::try_from(started.elapsed().as_millis()).unwrap_or(i32::MAX),
            result_code,
            result_msg: max_length(result_msg, RESULT_MSG_MAX),
        };
        let writer = state.writer.clone();
        tokio::spawn(async move {
            if let Err(error) = writer.write_access(log).await {
                tracing::error!(%error, "写入 API 访问日志失败");
            }
        });
    }
    response
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn sanitize_removes_keys_recursively() {
        let mut value =
            json!({"username": "a", "password": "p", "nested": [{"token": "t", "x": 1}]});
        sanitize(&mut value);
        assert_eq!(value, json!({"username": "a", "nested": [{"x": 1}]}));
        assert_eq!(
            param_map("id=1&id=2&password=x", None),
            Some(json!({"id": "1"}))
        );
    }

    /// 框架能按 `name` 取到的别名（`name[]`、`name[0]`）同样脱敏。
    #[test]
    fn sanitize_query_aliases() {
        assert_eq!(
            param_map(
                "password%5B%5D=p&refreshToken[]=r&token[0]=t&accessToken%5B1%5D%5B%5D=a&accessTokens%5B%5D=b&ids[]=1&username=u",
                None
            ),
            Some(json!({"ids[]": "1", "username": "u"}))
        );
        assert!(is_sensitive_param("accessTokens"));
        assert!(is_sensitive_param("accessTokens[0]"));
        assert!(is_sensitive_param("secret[]"));
        assert!(!is_sensitive_param("passwordx[]"));
        assert!(!is_sensitive_param("[password]"));
        assert!(!is_sensitive_param("x[password]"));
    }

    /// 收集交给存储的日志正文。
    #[derive(Clone, Default)]
    struct Collected(Arc<Mutex<Vec<String>>>);

    impl ApiLogWriter for Collected {
        fn write_access(&self, log: ApiAccessLog) -> BoxFuture<'_, Result<()>> {
            self.0
                .lock()
                .unwrap()
                .push(format!("access {}", log.request_params));
            Box::pin(async { Ok(()) })
        }
        fn write_error(&self, log: ApiErrorLog) -> BoxFuture<'_, Result<()>> {
            self.0
                .lock()
                .unwrap()
                .push(format!("error {}", log.request_params));
            Box::pin(async { Ok(()) })
        }
    }

    /// 访问日志和错误日志都经过同一份查询脱敏：别名形式的敏感参数不会交给存储。
    #[tokio::test]
    async fn access_and_error_logs_store_no_aliased_secret() {
        use axum::Router;
        use axum::routing::get;
        use tower::ServiceExt;

        const PLACEHOLDER: &str = "fixture-placeholder-value";
        let collected = Collected::default();
        let state = ApiLog::new(collected.clone(), true, "test");
        let app = Router::new()
            .route(
                "/admin-api/boom",
                get(|| async {
                    Err::<(), _>(crate::common::exception::Error::internal("fixture failure"))
                }),
            )
            .layer(axum::middleware::from_fn_with_state(state, api_log));
        let uri = format!(
            "/admin-api/boom?password%5B%5D={PLACEHOLDER}&token[0]={PLACEHOLDER}\
             &accessToken[]={PLACEHOLDER}&oldPassword%5B1%5D%5B%5D={PLACEHOLDER}&id=1"
        );
        let response = app
            .oneshot(Request::get(uri).body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(response.status(), axum::http::StatusCode::OK);
        // 写入在后台任务里完成
        for _ in 0..50 {
            if collected.0.lock().unwrap().len() == 2 {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        let stored = collected.0.lock().unwrap().clone();
        assert_eq!(stored.len(), 2, "{stored:?}");
        assert!(stored.iter().any(|log| log.starts_with("access ")));
        assert!(stored.iter().any(|log| log.starts_with("error ")));
        for log in &stored {
            assert!(!log.contains(PLACEHOLDER), "{log}");
            assert!(
                log.contains(r#"\"id\":\"1\""#) || log.contains(r#""id":"1""#),
                "{log}"
            );
        }
    }

    /// 路由追加的脱敏字段：本组路由的查询参数（含别名）与 JSON 请求体（递归）都删掉，
    /// 外层拒绝的请求同样生效；其它路由的同名字段照常记录。
    #[tokio::test]
    async fn route_sanitize_keys_apply_only_to_their_routes() {
        use axum::response::IntoResponse;
        use axum::routing::post;
        use tower::ServiceExt;

        const CODE: &str = "fixture-one-time-code";
        let collected = Collected::default();
        let state = ApiLog::new(collected.clone(), true, "test");
        let guarded = Router::new()
            .route(
                "/admin-api/auth/sms",
                post(|body: String| async move { body }),
            )
            .route(
                "/admin-api/auth/denied",
                post(|body: String| async move { body }),
            )
            .route_layer(axum::middleware::from_fn(
                |request: Request, next: Next| async move {
                    if request.uri().path().ends_with("/denied") {
                        return axum::http::StatusCode::FORBIDDEN.into_response();
                    }
                    next.run(request).await
                },
            ));
        let app = with_sanitize_keys(guarded, &["code"])
            .route(
                "/admin-api/dict/get",
                post(|body: String| async move { body }),
            )
            .layer(axum::middleware::from_fn_with_state(state, api_log));
        for uri in [
            format!("/admin-api/auth/sms?code[]={CODE}&mobile=1"),
            format!("/admin-api/auth/denied?code={CODE}"),
            "/admin-api/dict/get".to_string(),
        ] {
            let body =
                format!(r#"{{"mobile":"1","code":"{CODE}","nested":[{{"code":"{CODE}"}}]}}"#);
            app.clone()
                .oneshot(
                    Request::post(uri)
                        .header(CONTENT_TYPE, "application/json")
                        .body(Body::from(body))
                        .unwrap(),
                )
                .await
                .unwrap();
        }
        for _ in 0..50 {
            if collected.0.lock().unwrap().len() == 3 {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        let stored = collected.0.lock().unwrap().clone();
        assert_eq!(stored.len(), 3, "{stored:?}");
        let with_code: Vec<_> = stored.iter().filter(|log| log.contains(CODE)).collect();
        assert_eq!(with_code.len(), 1, "{stored:?}");
        assert!(stored.iter().any(|log| log.contains(r#"\"mobile\":\"1\""#)));
        let mut value = json!({"code": 1, "code[0]": 2, "list": [{"code": 3, "x": 4}], "codex": 5});
        sanitize_extra(&mut value, &["code"]);
        assert_eq!(value, json!({"list": [{"x": 4}], "codex": 5}));
    }

    /// 表单字段排在查询参数之后并入 `query`（同名取第一个），经同一份脱敏；没有参数时为 `None`。
    #[test]
    fn form_fields_join_query_and_are_sanitized() {
        assert_eq!(
            param_map(
                "id=1",
                Some(b"id=2&accessTokens=a&accessTokens%5B%5D=b&password=p&name=%E8%8A%8B+x")
            ),
            Some(json!({"id": "1", "name": "芋 x"}))
        );
        assert_eq!(param_map("", Some(b"")), None);
        assert_eq!(param_map("", None), None);
        let headers = |value: &str| {
            let mut headers = axum::http::HeaderMap::new();
            headers.insert(CONTENT_TYPE, value.parse().unwrap());
            headers
        };
        assert_eq!(
            body_kind(&headers("application/json;charset=UTF-8")),
            Some(BodyKind::Json)
        );
        assert_eq!(
            body_kind(&headers("Application/X-WWW-Form-Urlencoded; charset=UTF-8")),
            Some(BodyKind::Form)
        );
        assert_eq!(body_kind(&headers("multipart/form-data; boundary=x")), None);
        assert_eq!(body_kind(&axum::http::HeaderMap::new()), None);
    }

    async fn wait_for(collected: &Collected, count: usize) -> Vec<String> {
        for _ in 0..50 {
            if collected.0.lock().unwrap().len() >= count {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        collected.0.lock().unwrap().clone()
    }

    /// 凭据字段在日志入口删除：外层（如认证）在路由之前就拒绝、没有路由响应扩展时，查询串里的
    /// `accessTokens` 及其别名同样不进日志；处理器读到的表单请求体里的凭据也不进日志。
    #[tokio::test]
    async fn credentials_are_dropped_at_log_entry() {
        use axum::response::IntoResponse;
        use axum::routing::delete;
        use tower::ServiceExt;

        const PLACEHOLDER: &str = "fixture-credential-placeholder";
        let collected = Collected::default();
        let state = ApiLog::new(collected.clone(), true, "test");
        // 读表单请求体的处理器：DELETE 同样合并查询串与表单（`ServletParams`）
        let app = Router::new()
            .route(
                "/admin-api/tokens/delete-list",
                delete(
                    |crate::web::ServletParams(params): crate::web::ServletParams| async move {
                        params
                            .required_string_list("accessTokens")
                            .unwrap()
                            .len()
                            .to_string()
                    },
                ),
            )
            // 模拟认证层：带 `reject` 头的请求在路由之前返回 401
            .layer(axum::middleware::from_fn(
                |request: Request, next: Next| async move {
                    if request.headers().contains_key("reject") {
                        return axum::http::StatusCode::UNAUTHORIZED.into_response();
                    }
                    next.run(request).await
                },
            ))
            .layer(axum::middleware::from_fn_with_state(state, api_log));
        let form = format!("accessTokens={PLACEHOLDER}&accessTokens%5B%5D={PLACEHOLDER}&keep=1");
        for reject in [true, false] {
            let mut request = Request::delete(format!(
                "/admin-api/tokens/delete-list?accessTokens={PLACEHOLDER}&accessTokens[0]={PLACEHOLDER}&id=9"
            ))
            .header(CONTENT_TYPE, "application/x-www-form-urlencoded")
            .body(Body::from(form.clone()))
            .unwrap();
            if reject {
                request
                    .headers_mut()
                    .insert("reject", axum::http::HeaderValue::from_static("1"));
            }
            let response = app.clone().oneshot(request).await.unwrap();
            let expected = if reject {
                axum::http::StatusCode::UNAUTHORIZED
            } else {
                axum::http::StatusCode::OK
            };
            assert_eq!(response.status(), expected);
        }
        let stored = wait_for(&collected, 2).await;
        assert_eq!(stored.len(), 2, "{stored:?}");
        for log in &stored {
            assert!(!log.contains(PLACEHOLDER), "{log}");
            assert!(log.contains(r#"\"id\":\"9\""#), "{log}");
        }
        // 处理器读了表单：非凭据字段并入 query；被拒绝的请求没有读请求体，不含表单字段
        assert_eq!(
            stored
                .iter()
                .filter(|log| log.contains(r#"\"keep\":\"1\""#))
                .count(),
            1,
            "{stored:?}"
        );
    }

    #[test]
    fn truncate() {
        assert_eq!(max_length("abcdef".into(), 5), "ab...");
        assert_eq!(max_length("abc".into(), 5), "abc");
    }

    async fn read_all(body: Body) -> std::result::Result<Vec<u8>, axum::Error> {
        let mut stream = body.into_data_stream();
        let mut out = Vec::new();
        while let Some(chunk) = stream.next().await {
            out.extend_from_slice(&chunk?);
        }
        Ok(out)
    }

    #[tokio::test]
    async fn tee_passes_small_body_and_captures_it() {
        let capture = Capture::default();
        let body = tee(
            Body::from(r#"{"name":"a","password":"p"}"#),
            capture.clone(),
        );
        assert_eq!(
            read_all(body).await.unwrap(),
            br#"{"name":"a","password":"p"}"#
        );
        assert_eq!(captured_json(Some(capture)), Some(json!({"name": "a"})));
    }

    #[tokio::test]
    async fn tee_keeps_oversized_body_intact_for_the_handler() {
        // 分多块、总量超过日志上限：处理器读到全部原始字节，日志不记 body
        let chunk = vec![b' '; MAX_BODY_BYTES / 2 + 1];
        let chunks: Vec<std::result::Result<Vec<u8>, std::io::Error>> =
            vec![Ok(chunk.clone()), Ok(chunk.clone()), Ok(b"{}".to_vec())];
        let capture = Capture::default();
        let body = tee(
            Body::from_stream(futures_util::stream::iter(chunks)),
            capture.clone(),
        );
        let read = read_all(body).await.unwrap();
        assert_eq!(read.len(), chunk.len() * 2 + 2);
        assert!(read.ends_with(b"{}"));
        assert_eq!(captured_json(Some(capture)), None);
    }

    #[tokio::test]
    async fn tee_passes_read_errors_through() {
        let chunks: Vec<std::result::Result<Vec<u8>, std::io::Error>> =
            vec![Ok(b"{".to_vec()), Err(std::io::Error::other("断开"))];
        let capture = Capture::default();
        let body = tee(
            Body::from_stream(futures_util::stream::iter(chunks)),
            capture.clone(),
        );
        assert!(read_all(body).await.is_err());
        assert_eq!(captured_json(Some(capture)), None);
    }
}
