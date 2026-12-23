//! 日志中间件：请求体旁路复制、参数脱敏，按响应写访问日志与错误日志，对应 Java `ApiAccessLogFilter`。

use std::panic::AssertUnwindSafe;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Instant;

use axum::body::Body;
use axum::body::HttpBody;
use axum::extract::{Request, State};
use axum::http::header::CONTENT_TYPE;
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use futures_util::{FutureExt, StreamExt};
use serde::Serialize;
use serde_json::{Map, Value};
use tokio::sync::watch;
use tokio::task::JoinHandle;
use tracing::Instrument;

use super::access::{
    AccessLogDisabled, AccessLogOperateType, AccessLogSanitizeKeys, ApiAccessLog, HandlerResolved,
    ResultMeta,
};
use super::error::{ApiErrorLog, InternalErrorInfo};
use super::routes;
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
    /// 每个独立执行的写请求与日志写入持有一个接收端。
    active: Arc<watch::Sender<()>>,
}

impl ApiLog {
    pub fn new(writer: impl ApiLogWriter, access_enable: bool, application_name: &str) -> Self {
        Self {
            writer: Arc::new(writer),
            access_enable,
            application_name: application_name.into(),
            active: Arc::new(watch::Sender::new(())),
        }
    }

    /// HTTP 排空后等待客户端已断开的写请求与日志写入结束。
    pub async fn wait(&self) {
        self.active.closed().await;
    }

    fn spawn<T: Send + 'static>(
        &self,
        task: impl Future<Output = T> + Send + 'static,
    ) -> JoinHandle<T> {
        let active = self.active.subscribe();
        tokio::spawn(async move {
            let _active = active;
            task.await
        })
    }
}

fn is_api(path: &str) -> bool {
    path.starts_with("/admin-api") || path.starts_with("/app-api")
}

/// 递归删除脱敏字段。
fn sanitize(value: &mut Value) {
    match value {
        Value::Object(map) => {
            map.retain(|key, _| !is_sensitive_param(key));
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
        // Hutool ServletUtil.getParamMap 按逗号连接重复值，查询参数在表单字段前。
        let item = map.entry(key.into_owned()).or_insert(Value::Null);
        if let Value::String(text) = item {
            text.push(',');
            text.push_str(&value);
        } else {
            *item = Value::String(value.into_owned());
        }
    }
    // Java HashMap 按桶遍历，同桶保持首次出现的顺序。默认容量 16，负载因子 0.75。
    let buckets = (map.len() * 4).div_ceil(3).max(16).next_power_of_two();
    let bucket = |key: &str| {
        let hash = key
            .encode_utf16()
            .fold(0u32, |h, c| h.wrapping_mul(31).wrapping_add(c.into()));
        ((hash ^ (hash >> 16)) as usize) & (buckets - 1)
    };
    let mut entries: Vec<_> = map.into_iter().collect();
    entries.sort_by_key(|(key, _)| bucket(key));
    let value = Value::Object(entries.into_iter().collect());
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

struct LogFormatter;
impl serde_json::ser::Formatter for LogFormatter {
    fn write_f64<W: std::io::Write + ?Sized>(
        &mut self,
        writer: &mut W,
        value: f64,
    ) -> std::io::Result<()> {
        writer.write_all(crate::common::util::json::java_double(value).as_bytes())
    }
}

fn to_json_string(value: &Option<Value>) -> Value {
    let Some(value) = value else {
        return Value::Null;
    };
    let mut out = Vec::new();
    value
        .serialize(&mut serde_json::Serializer::with_formatter(
            &mut out,
            LogFormatter,
        ))
        .expect("JSON 值可写入字节数组");
    Value::String(String::from_utf8(out).expect("JSON 输出是 UTF-8"))
}

/// `request_params` 列：`{"query":...,"body":...}`，键序与 Java 落库一致（`query` 在前）。
fn request_params(query: Value, body: Value) -> String {
    format!(r#"{{"query":{query},"body":{body}}}"#)
}

/// 全局中间件。
pub async fn api_log(State(state): State<ApiLog>, request: Request, next: Next) -> Response {
    let path = request.uri().path().to_owned();
    if !is_api(&path) {
        return next.run(request).await;
    }
    // Hyper 在客户端断开时会丢弃请求 future。写请求同 Servlet 一样完成处理并记录真实结果，
    // 读请求（含长连接）仍随客户端断开释放。
    if request.method().is_safe() {
        return handle_and_log(state, request, next, path).await;
    }
    let running = state.spawn(handle_and_log(state.clone(), request, next, path).in_current_span());
    match running.await {
        Ok(response) => response,
        Err(error) => crate::Error::internal(error).into_response(),
    }
}

async fn handle_and_log(state: ApiLog, request: Request, next: Next, path: String) -> Response {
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
    // 小 JSON 请求也可能在认证过滤器或方法匹配处结束，日志先取得正文，后续照常解析。
    // 大正文或长度未知的流仍旁路复制，不为日志整包缓冲。
    let mut early = None;
    let (request, capture) = if kind == Some(BodyKind::Json)
        && body
            .size_hint()
            .upper()
            .is_some_and(|size| size <= MAX_BODY_BYTES as u64)
    {
        let bytes = match axum::body::to_bytes(body, MAX_BODY_BYTES).await {
            Ok(bytes) => bytes,
            Err(error) => {
                return crate::web::body_read_error(axum::http::StatusCode::BAD_REQUEST, error)
                    .into_response();
            }
        };
        early = Some(bytes.clone());
        (Request::from_parts(parts, Body::from(bytes)), None)
    } else if kind.is_some() {
        let capture = Capture::default();
        let body = tee(body, capture.clone());
        (Request::from_parts(parts, body), Some(capture))
    } else {
        (Request::from_parts(parts, body), None)
    };
    // 处理器 panic 同 Java 未捕获的异常：返回系统异常并写错误日志
    let response = AssertUnwindSafe(next.run(request))
        .catch_unwind()
        .await
        .unwrap_or_else(|panic| {
            let reason = panic
                .downcast_ref::<String>()
                .map(String::as_str)
                .or_else(|| panic.downcast_ref::<&str>().copied())
                .unwrap_or("未知原因");
            crate::Error::internal(format!("处理请求时 panic：{reason}")).into_response()
        });
    let captured = captured_bytes(capture);
    let (form, json) = match kind {
        Some(BodyKind::Form) => (captured, None),
        Some(BodyKind::Json) => (None, captured),
        None => (None, None),
    };
    let mut query = param_map(&query_string, form.as_deref());
    let mut body = early.as_deref().or(json.as_deref()).and_then(body_json);
    // 匹配到处理器时才有 Java 路由的元数据（ApiAccessLogFilter 取 HandlerMethod 上的注解）
    let resolved = response.extensions().get::<HandlerResolved>().is_some();
    let route = response
        .extensions()
        .get::<HandlerResolved>()
        .and_then(|matched| routes::lookup(&method, &matched.0));
    let route_keys = response
        .extensions()
        .get::<AccessLogSanitizeKeys>()
        .map(|keys| keys.0)
        .unwrap_or_default();
    for keys in [
        route.map(|route| route.sanitize_keys).unwrap_or_default(),
        routes::family_sanitize_keys(&path),
        route_keys,
    ] {
        if keys.is_empty() {
            continue;
        }
        for value in [&mut query, &mut body].into_iter().flatten() {
            sanitize_extra(value, keys);
        }
    }
    let access_enable = state.access_enable
        && response.extensions().get::<AccessLogDisabled>().is_none()
        && !route.is_some_and(|route| route.disabled);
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
        .unwrap_or((
            0,
            if path.starts_with("/admin-api/") {
                2
            } else {
                1
            },
        ));
    if let Some(error) = internal {
        let params = request_params(
            query.clone().unwrap_or_else(|| Value::Object(Map::new())),
            to_json_string(&body),
        );
        let site = error
            .site
            .unwrap_or_else(|| crate::common::exception::ErrorSite {
                class_name: String::new(),
                file_name: String::new(),
                method_name: String::new(),
                line_number: 0,
            });
        let log = ApiErrorLog {
            trace_id: String::new(),
            user_id,
            user_type,
            tenant_id,
            application_name: state.application_name.to_string(),
            request_method: method.to_string(),
            request_url: path.clone(),
            request_params: max_length(params, REQUEST_PARAMS_MAX),
            user_ip: client.ip.clone(),
            user_agent: client.user_agent.clone(),
            exception_time: now(),
            exception_name: error.name,
            exception_message: error.message,
            exception_root_cause_message: error.root_cause,
            exception_stack_trace: error.chain,
            exception_class_name: site.class_name,
            exception_file_name: site.file_name,
            exception_method_name: site.method_name,
            exception_line_number: site.line_number,
        };
        let writer = state.writer.clone();
        state.spawn(async move {
            if let Err(error) = writer.write_error(log).await {
                tracing::error!(%error, "写入 API 错误日志失败");
            }
        });
    }
    if access_enable {
        let (result_code, result_msg) = result
            .map(|meta| (meta.code, meta.msg))
            .unwrap_or((0, String::new()));
        // `@ApiAccessLog(requestEnable = false)`：不记请求参数（列为 NULL）
        let params = (!route.is_some_and(|route| route.request_disabled)).then(|| {
            let params = request_params(to_json_string(&query), to_json_string(&body));
            max_length(params, REQUEST_PARAMS_MAX)
        });
        // TenantVisitContextInterceptor 在访问日志记录前已恢复原租户，异常日志在恢复前记录。
        let tenant_id = user
            .as_ref()
            .filter(|u| u.visit_tenant_id.is_some())
            .map_or(tenant_id, |u| u.tenant_id);
        let log = ApiAccessLog {
            trace_id: String::new(),
            user_id,
            user_type,
            tenant_id,
            application_name: state.application_name.to_string(),
            request_method: method.to_string(),
            request_url: path,
            request_params: params,
            user_ip: client.ip,
            user_agent: client.user_agent,
            operate_module: route.map(|route| route.module.to_owned()),
            operate_name: route.map(|route| route.name.to_owned()),
            // 过滤器阶段结束（未登录、租户校验失败）与没有匹配到路由（404、405）时不写，取列默认值 0
            operate_type: resolved.then(|| {
                explicit_operate_type.unwrap_or_else(|| routes::operate_type_of(route, &method))
            }),
            begin_time: begin,
            end_time: now(),
            duration: i32::try_from(started.elapsed().as_millis()).unwrap_or(i32::MAX),
            result_code,
            result_msg: max_length(result_msg, RESULT_MSG_MAX),
        };
        let writer = state.writer.clone();
        state.spawn(async move {
            if let Err(error) = writer.write_access(log).await {
                tracing::error!(%error, "写入 API 访问日志失败");
            }
        });
    }
    response
}

#[cfg(test)]
mod tests {
    use axum::Router;
    use serde_json::json;

    use super::*;
    use crate::apilog::with_sanitize_keys;

    #[test]
    fn servlet_query_and_jackson_body_order() {
        let query = param_map("pageNo=1&pageSize=10&key=k&x=1&x=2", None);
        assert_eq!(
            query.unwrap().to_string(),
            r#"{"pageNo":"1","x":"1,2","pageSize":"10","key":"k"}"#
        );
        let body = body_json(
            br#"{"username":"u","password":"p","nested":{"token":1,"keep":[1.0,10000000.0]}}"#,
        );
        assert_eq!(
            to_json_string(&body),
            r#"{"username":"u","nested":{"keep":[1.0,1.0E7]}}"#
        );
    }

    #[test]
    fn request_params_keeps_query_first() {
        assert_eq!(
            request_params(json!({"ids": ""}), Value::Null),
            r#"{"query":{"ids":""},"body":null}"#
        );
        assert_eq!(
            request_params(to_json_string(&Some(json!({"x": "1"}))), Value::Null),
            r#"{"query":"{\"x\":\"1\"}","body":null}"#
        );
    }

    #[test]
    fn sanitize_removes_keys_recursively() {
        let mut value =
            json!({"username": "a", "password": "p", "nested": [{"token": "t", "x": 1}]});
        sanitize(&mut value);
        assert_eq!(value, json!({"username": "a", "nested": [{"x": 1}]}));
        assert_eq!(
            param_map("id=1&id=2&password=x", None),
            Some(json!({"id": "1,2"}))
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
                .push(format!("access {}", log.request_params.unwrap_or_default()));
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

    /// 表单字段排在查询参数之后并入 `query`（同名用逗号拼接），经同一份脱敏；没有参数时为 `None`。
    #[test]
    fn form_fields_join_query_and_are_sanitized() {
        assert_eq!(
            param_map(
                "id=1",
                Some(b"id=2&accessTokens=a&accessTokens%5B%5D=b&password=p&name=%E8%8A%8B+x")
            ),
            Some(json!({"id": "1,2", "name": "芋 x"}))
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

    /// 收集访问日志本身。
    #[derive(Clone, Default)]
    struct AccessRows(Arc<Mutex<Vec<ApiAccessLog>>>);

    impl ApiLogWriter for AccessRows {
        fn write_access(&self, log: ApiAccessLog) -> BoxFuture<'_, Result<()>> {
            self.0.lock().unwrap().push(log);
            Box::pin(async { Ok(()) })
        }
        fn write_error(&self, _log: ApiErrorLog) -> BoxFuture<'_, Result<()>> {
            Box::pin(async { Ok(()) })
        }
    }

    #[tokio::test]
    async fn disconnected_write_logs_result() {
        use tokio::sync::Notify;
        use tower::ServiceExt;

        let rows = AccessRows::default();
        let started = Arc::new(Notify::new());
        let release = Arc::new(Notify::new());
        let handler = {
            let started = started.clone();
            let release = release.clone();
            move || async move {
                started.notify_one();
                release.notified().await;
                crate::Error::bad_request("套餐使用中".to_owned())
            }
        };
        let state = ApiLog::new(rows.clone(), true, "test");
        let app = Router::new()
            .route("/admin-api/package", axum::routing::delete(handler))
            .layer(axum::middleware::from_fn_with_state(state.clone(), api_log));
        let request = Request::delete("/admin-api/package")
            .body(Body::empty())
            .unwrap();
        let client = tokio::spawn(app.oneshot(request));
        started.notified().await;
        client.abort();
        assert!(client.await.unwrap_err().is_cancelled());
        assert!(rows.0.lock().unwrap().is_empty());
        assert!(
            state.wait().now_or_never().is_none(),
            "停机应等待客户端已断开的写请求"
        );
        release.notify_one();
        tokio::time::timeout(std::time::Duration::from_secs(1), state.wait())
            .await
            .expect("写请求与日志写入都结束后不再等待");
        let stored = rows.0.lock().unwrap();
        assert_eq!(stored.len(), 1);
        assert_eq!(stored[0].result_code, 400);
        assert_eq!(stored[0].result_msg, "套餐使用中");
    }

    /// 处理器 panic 时返回系统异常，访问日志与错误日志照常写入。
    #[tokio::test]
    async fn handler_panic_is_logged() {
        use axum::routing::get;
        use tower::ServiceExt;

        async fn boom() -> &'static str {
            panic!("fixture panic")
        }
        let collected = Collected::default();
        let state = ApiLog::new(collected.clone(), true, "test");
        let app = Router::new()
            .route("/admin-api/panic", get(boom).post(boom))
            .layer(axum::middleware::from_fn_with_state(state.clone(), api_log));
        for request in [
            Request::get("/admin-api/panic"),
            Request::post("/admin-api/panic"),
        ] {
            let request = request.body(Body::empty()).unwrap();
            let response = app.clone().oneshot(request).await.unwrap();
            let body = axum::body::to_bytes(response.into_body(), 1024)
                .await
                .unwrap();
            let body: Value = serde_json::from_slice(&body).unwrap();
            assert_eq!(body["code"], 500);
        }
        state.wait().await;
        let stored = collected.0.lock().unwrap().clone();
        for kind in ["access ", "error "] {
            let count = stored.iter().filter(|log| log.starts_with(kind)).count();
            assert_eq!(count, 2, "{stored:?}");
        }
    }

    /// 匹配到处理器的请求取 Java 路由表的模块、操作名、操作分类与开关；过滤器阶段结束、没有匹配到路由的
    /// 请求三列都不写；家族多删的键按请求路径删除，与是否匹配无关。
    #[tokio::test]
    async fn handler_metadata_only_after_resolution() {
        use axum::extract::MatchedPath;
        use axum::http::Method;
        use axum::response::IntoResponse;
        use axum::routing::{get, post};
        use tower::ServiceExt;

        use crate::apilog::HandlerResolved;

        let rows = AccessRows::default();
        let state = ApiLog::new(rows.clone(), true, "test");
        // 模拟登录过滤：带 `reject` 头的请求在匹配处理器之前返回；其余写入匹配到的路由模式
        let resolve = |request: Request, next: Next| async move {
            if request.headers().contains_key("reject") {
                return axum::http::StatusCode::UNAUTHORIZED.into_response();
            }
            let matched = request.extensions().get::<MatchedPath>().cloned();
            let mut response = next.run(request).await;
            if let Some(matched) = matched {
                response
                    .extensions_mut()
                    .insert(HandlerResolved(matched.as_str().into()));
            }
            response
        };
        let app = Router::new()
            .route(
                "/admin-api/system/auth/get-permission-info",
                get(|| async { "ok" }),
            )
            .route(
                "/admin-api/system/auth/create-qrcode",
                post(|| async { "ok" }),
            )
            .route(
                "/admin-api/system/notify-message/get-unread-count",
                get(|| async { "0" }),
            )
            .route("/admin-api/infra/config/create", post(|| async { "ok" }))
            .route_layer(axum::middleware::from_fn(resolve))
            .method_not_allowed_fallback(crate::security::method_not_allowed)
            // 日志旁路只记录下游实际读取的字节。模拟下游读取，再检查各分支的脱敏结果。
            .layer(axum::middleware::from_fn(
                |request: Request, next: Next| async move {
                    let (parts, body) = request.into_parts();
                    let bytes = axum::body::to_bytes(body, 1024).await.unwrap();
                    next.run(Request::from_parts(parts, Body::from(bytes)))
                        .await
                },
            ))
            .layer(axum::middleware::from_fn_with_state(state, api_log));
        let send = |method: Method, uri: &str, reject: bool, body: &str| {
            let mut request = Request::builder()
                .method(method)
                .uri(uri)
                .header(CONTENT_TYPE, "application/json")
                .header("user-agent", uri)
                .body(Body::from(body.to_owned()))
                .unwrap();
            if reject {
                request
                    .headers_mut()
                    .insert("reject", axum::http::HeaderValue::from_static("1"));
            }
            app.clone().oneshot(request)
        };
        let config = r#"{"key":"k","value":"fixture-config-value"}"#;
        for (method, uri, reject, body) in [
            (
                Method::GET,
                "/admin-api/system/auth/get-permission-info",
                false,
                "",
            ),
            (
                Method::HEAD,
                "/admin-api/system/auth/get-permission-info?h",
                false,
                "",
            ),
            (
                Method::GET,
                "/admin-api/system/auth/get-permission-info?r",
                true,
                "",
            ),
            (
                Method::POST,
                "/admin-api/system/auth/create-qrcode",
                false,
                "{}",
            ),
            (
                Method::GET,
                "/admin-api/system/notify-message/get-unread-count",
                false,
                "",
            ),
            (
                Method::POST,
                "/admin-api/infra/config/create",
                false,
                config,
            ),
            (
                Method::POST,
                "/admin-api/infra/config/create?r",
                true,
                config,
            ),
            (
                Method::PUT,
                "/admin-api/infra/config/create?m",
                false,
                config,
            ),
            (Method::GET, "/admin-api/missing", false, ""),
        ] {
            send(method, uri, reject, body).await.unwrap();
        }
        for _ in 0..50 {
            if rows.0.lock().unwrap().len() >= 8 {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        let mut stored = rows.0.lock().unwrap().clone();
        stored.sort_by(|a, b| a.user_agent.cmp(&b.user_agent));
        let summary: Vec<_> = stored
            .iter()
            .map(|log| {
                (
                    log.request_method.as_str(),
                    log.user_agent.as_str(),
                    log.operate_module.as_deref(),
                    log.operate_name.as_deref(),
                    log.operate_type,
                    log.request_params.is_some(),
                )
            })
            .collect();
        let auth = Some("管理后台 - 认证");
        let info = Some("获取登录用户的权限信息");
        let config_module = Some("管理后台 - 参数配置");
        // 未读数关闭了访问日志，不出现
        assert_eq!(
            summary,
            vec![
                (
                    "POST",
                    "/admin-api/infra/config/create",
                    config_module,
                    Some("创建参数配置"),
                    Some(2),
                    true
                ),
                (
                    "PUT",
                    "/admin-api/infra/config/create?m",
                    None,
                    None,
                    None,
                    true
                ),
                (
                    "POST",
                    "/admin-api/infra/config/create?r",
                    None,
                    None,
                    None,
                    true
                ),
                ("GET", "/admin-api/missing", None, None, None, true),
                (
                    "POST",
                    "/admin-api/system/auth/create-qrcode",
                    auth,
                    Some("生成扫码登录二维码"),
                    Some(2),
                    false
                ),
                (
                    "GET",
                    "/admin-api/system/auth/get-permission-info",
                    auth,
                    info,
                    Some(1),
                    true
                ),
                (
                    "HEAD",
                    "/admin-api/system/auth/get-permission-info?h",
                    auth,
                    info,
                    Some(0),
                    true
                ),
                (
                    "GET",
                    "/admin-api/system/auth/get-permission-info?r",
                    None,
                    None,
                    None,
                    true
                ),
            ]
        );
        for log in stored
            .iter()
            .filter(|log| log.request_url.ends_with("/config/create"))
        {
            let params = log.request_params.as_deref().unwrap();
            assert!(!params.contains("fixture-config-value"), "{params}");
            assert!(params.contains(r#"\"key\":\"k\""#), "{params}");
        }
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
