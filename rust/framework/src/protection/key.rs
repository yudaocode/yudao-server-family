//! Key 解析器，对应 Java 的 `RateLimiterKeyResolver`、`IdempotentKeyResolver` 及其 Default、User、ClientIp、
//! ServerNode、Expression 五种实现。
//!
//! Java 的 `DefaultRateLimiterKeyResolver` 取 `MD5(方法签名 + 方法参数)`：方法签名是被拦截的方法，参数是
//! Spring MVC 绑定后的 `@RequestParam`、`@PathVariable`、`@RequestBody`（Servlet 与 `MultipartFile` 对象
//! 被 `StrUtils.joinMethodArgs` 忽略）。Rust 没有方法签名与绑定后的参数对象，对应关系是：
//!
//! | Java | Rust |
//! | --- | --- |
//! | 方法签名 | `{HTTP 方法} {完整请求路径}`（路径变量的值已含在路径里，对应 `@PathVariable`） |
//! | `@RequestParam` | 查询串，按名称、值排序后拼接，与参数顺序无关 |
//! | `@RequestBody` | JSON 请求体规范化（成员按名称排序、去空白）后拼接，与成员顺序、缩进无关；表单体同查询串；其它类型取原始字节；`multipart/*` 忽略 |
//!
//! 与 Java 一样，用户级再加登录用户编号与用户类型，IP 级再加客户端 IP，节点级再加 `主机@进程号`，
//! 摘要同样是 32 位小写十六进制 MD5。Redis 键里的方法签名部分在两种语言间不可能相同，所以 Default 等
//! 解析出的键不会与同一 Redis 里的 Java 实例互通（各限各的）；需要跨语言共用同一计数时用
//! [`KeyResolver::expression`] 自行拼出与 Java 一致的键。
//!
//! Java `ExpressionRateLimiterKeyResolver` 用 SpEL 取方法参数（`#reqVO.mobile`）。Rust 没有表达式引擎，
//! 也没有参数名，改用闭包读取 [`KeyContext`]（`query`、`header`、`json`、`json_str`、`login_user`、`client_ip`）；
//! 闭包返回的字符串原样作为键（不做 MD5，与 Java 一致），返回 `None` 时键为 `null`（Java 对 `null` 取
//! `String.format("%s", null)`）。

use std::fmt;
use std::sync::{Arc, OnceLock};

use axum::body::{Body, Bytes};
use axum::extract::{FromRequestParts, Request};
use axum::http::header::CONTENT_TYPE;
use axum::http::{HeaderMap, StatusCode};
use serde_json::Value;

use super::digest::md5_hex;
use crate::common::exception::Result;
use crate::security::{LoginUser, RequestPath};
use crate::web::{ClientInfo, MAX_REQUEST_BODY_BYTES, body_read_error};

/// 解析 Key 时可读取的请求信息，对应 Java `JoinPoint` 与 `WebFrameworkUtils`、`ServletUtils` 取到的内容。
#[derive(Debug, Clone)]
pub struct KeyContext {
    method: String,
    path: String,
    query: Vec<(String, String)>,
    headers: HeaderMap,
    body: Bytes,
    login_user: Option<LoginUser>,
    client_ip: String,
}

impl KeyContext {
    /// HTTP 方法，如 `POST`。
    pub fn method(&self) -> &str {
        &self.method
    }

    /// 完整请求路径（不含查询串，已含路径变量的值）。
    pub fn path(&self) -> &str {
        &self.path
    }

    /// 第一个同名查询参数（已解码）。
    pub fn query(&self, name: &str) -> Option<&str> {
        self.query
            .iter()
            .find(|(key, _)| key == name)
            .map(|(_, value)| value.as_str())
    }

    /// 请求头（不区分大小写）。
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers.get(name).and_then(|value| value.to_str().ok())
    }

    /// 请求体原始字节（`multipart/*` 不读取，为空）。
    pub fn body(&self) -> &[u8] {
        &self.body
    }

    /// 请求体按 JSON 解析，不是合法 JSON 时为 `None`。
    pub fn json(&self) -> Option<Value> {
        serde_json::from_slice(&self.body).ok()
    }

    /// 取请求体 JSON 里 [JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901)（如 `/mobile`、`/user/id`）
    /// 指向的标量并转成字符串；字符串原样，数字与布尔取其文本，`null`、对象、数组与不存在时为 `None`。
    pub fn json_str(&self, pointer: &str) -> Option<String> {
        match self.json()?.pointer(pointer)? {
            Value::String(text) => Some(text.clone()),
            value @ (Value::Number(_) | Value::Bool(_)) => Some(value.to_string()),
            _ => None,
        }
    }

    /// 登录用户，对应 `WebFrameworkUtils.getLoginUserId()`、`getLoginUserType()`；未登录为 `None`。
    pub fn login_user(&self) -> Option<&LoginUser> {
        self.login_user.as_ref()
    }

    /// 客户端 IP，对应 `ServletUtils.getClientIP()`（与 [`ClientInfo`] 同一套提取规则）。
    pub fn client_ip(&self) -> &str {
        &self.client_ip
    }

    /// 方法签名的对应物。
    fn signature(&self) -> String {
        format!("{} {}", self.method, self.path)
    }

    /// 方法参数的对应物，见模块文档的对应关系表。
    fn args(&self) -> Vec<u8> {
        let mut args = sorted_pairs(&self.query).into_bytes();
        args.push(b'\n');
        args.extend_from_slice(&self.canonical_body());
        args
    }

    fn canonical_body(&self) -> Vec<u8> {
        if self.body.is_empty() {
            return Vec::new();
        }
        let content_type = self
            .header(CONTENT_TYPE.as_str())
            .unwrap_or_default()
            .to_ascii_lowercase();
        if content_type.contains("json")
            && let Some(value) = self.json()
        {
            let mut text = String::new();
            write_canonical(&value, &mut text);
            return text.into_bytes();
        }
        if content_type.contains("x-www-form-urlencoded") {
            let pairs: Vec<(String, String)> =
                form_urlencoded::parse(&self.body).into_owned().collect();
            return sorted_pairs(&pairs).into_bytes();
        }
        self.body.to_vec()
    }

    /// `MD5(方法签名 + 方法参数 + extra)`，各部分之间加分隔符以免相邻部分互相拼接出同一串。
    fn digest(&self, extra: Option<&str>) -> String {
        let mut material = self.signature().into_bytes();
        material.push(b'\n');
        material.extend_from_slice(&self.args());
        if let Some(extra) = extra {
            material.push(b'\n');
            material.extend_from_slice(extra.as_bytes());
        }
        md5_hex(&material)
    }
}

fn sorted_pairs(pairs: &[(String, String)]) -> String {
    let mut pairs: Vec<&(String, String)> = pairs.iter().collect();
    pairs.sort();
    pairs
        .iter()
        .map(|(key, value)| format!("{key}={value}"))
        .collect::<Vec<_>>()
        .join("&")
}

/// 成员按名称排序的紧凑 JSON。
fn write_canonical(value: &Value, out: &mut String) {
    match value {
        Value::Object(map) => {
            let mut entries: Vec<_> = map.iter().collect();
            entries.sort_by(|left, right| left.0.cmp(right.0));
            out.push('{');
            for (index, (key, member)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                out.push_str(&Value::String(key.clone()).to_string());
                out.push(':');
                write_canonical(member, out);
            }
            out.push('}');
        }
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_canonical(item, out);
            }
            out.push(']');
        }
        scalar => out.push_str(&scalar.to_string()),
    }
}

type ExpressionFn = dyn Fn(&KeyContext) -> Option<String> + Send + Sync;

/// Key 解析器，对应 `keyResolver` 的五个实现；默认 [`KeyResolver::Default`]。
///
/// Java 的 `@Idempotent` 只有 Default、User、Expression 三种；这里两个功能共用同一枚举，幂等也可以选
/// `ClientIp`、`ServerNode`（Java 没有，是超集）。
#[derive(Clone, Default)]
pub enum KeyResolver {
    /// 全局级别：同一接口、同一参数共用一个键，对应 `DefaultRateLimiterKeyResolver`。
    #[default]
    Default,
    /// 用户级别：再加登录用户编号与用户类型，对应 `UserRateLimiterKeyResolver`。
    User,
    /// 客户端 IP 级别，对应 `ClientIpRateLimiterKeyResolver`。
    ClientIp,
    /// 服务器节点级别（`主机@进程号`），对应 `ServerNodeRateLimiterKeyResolver`。
    ServerNode,
    /// 自定义，替代 SpEL（`keyArg`），见 [`KeyResolver::expression`]。
    Expression(Arc<ExpressionFn>),
}

impl fmt::Debug for KeyResolver {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Default => f.write_str("Default"),
            Self::User => f.write_str("User"),
            Self::ClientIp => f.write_str("ClientIp"),
            Self::ServerNode => f.write_str("ServerNode"),
            Self::Expression(_) => f.write_str("Expression(..)"),
        }
    }
}

impl KeyResolver {
    /// 自定义解析，对应 `ExpressionRateLimiterKeyResolver` + `keyArg`。
    ///
    /// ```ignore
    /// // @RateLimiter(keyResolver = ExpressionRateLimiterKeyResolver.class, keyArg = "#reqVO.mobile")
    /// KeyResolver::expression(|ctx| ctx.json_str("/mobile"))
    /// ```
    pub fn expression(
        resolve: impl Fn(&KeyContext) -> Option<String> + Send + Sync + 'static,
    ) -> Self {
        Self::Expression(Arc::new(resolve))
    }

    pub(super) fn resolve(&self, context: &KeyContext) -> String {
        match self {
            Self::Default => context.digest(None),
            Self::User => {
                let user = context.login_user();
                let id = user.map_or_else(|| "null".to_owned(), |user| user.id.to_string());
                let user_type =
                    user.map_or_else(|| "null".to_owned(), |user| user.user_type.to_string());
                context.digest(Some(&format!("{id}:{user_type}")))
            }
            Self::ClientIp => context.digest(Some(context.client_ip())),
            Self::ServerNode => context.digest(Some(server_node())),
            Self::Expression(resolve) => resolve(context).unwrap_or_else(|| "null".to_owned()),
        }
    }
}

/// 本进程的节点标识 `主机@进程号`，对应 `String.format("%s@%d", SystemUtil.getHostInfo().getAddress(),
/// SystemUtil.getCurrentPID())`。主机取本机出口网卡的 IP（对应 Java 的本机地址，不发送任何报文），取不到时
/// 退回主机名。
fn server_node() -> &'static str {
    static NODE: OnceLock<String> = OnceLock::new();
    NODE.get_or_init(|| format!("{}@{}", local_host(), std::process::id()))
}

fn local_host() -> String {
    let address = std::net::UdpSocket::bind(("0.0.0.0", 0))
        .and_then(|socket| {
            // UDP connect 只选路由，不发包
            socket.connect(("192.0.2.1", 9))?;
            socket.local_addr()
        })
        .map(|address| address.ip())
        .ok()
        .filter(|ip| !ip.is_unspecified());
    if let Some(ip) = address {
        return ip.to_string();
    }
    ["HOSTNAME", "COMPUTERNAME"]
        .iter()
        .find_map(|name| std::env::var(name).ok().filter(|value| !value.is_empty()))
        .or_else(|| {
            std::fs::read_to_string("/etc/hostname")
                .ok()
                .map(|text| text.trim().to_owned())
                .filter(|text| !text.is_empty())
        })
        .unwrap_or_else(|| "unknown".to_owned())
}

/// 读出 Key 需要的请求信息，并把（可能已被读完的）请求体放回请求里继续往下传。
///
/// 请求体最多读 [`MAX_REQUEST_BODY_BYTES`]（与 server 的全局请求体上限相同），超过报 400；`multipart/*`
/// 不读取（Java 的 `MultipartFile` 参数同样被忽略），上传接口不会因此被整体缓冲到内存。
pub(super) async fn capture(request: Request) -> Result<(Request, KeyContext)> {
    let (mut parts, body) = request.into_parts();
    let client_ip = ClientInfo::from_request_parts(&mut parts, &())
        .await
        .map(|client| client.ip)
        .unwrap_or_default();
    let path = parts
        .extensions
        .get::<RequestPath>()
        .map_or_else(|| parts.uri.path().to_owned(), |path| path.0.clone());
    let query = parts
        .uri
        .query()
        .map(|query| {
            form_urlencoded::parse(query.as_bytes())
                .into_owned()
                .collect()
        })
        .unwrap_or_default();
    let multipart = parts
        .headers
        .get(CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| {
            value
                .trim_start()
                .to_ascii_lowercase()
                .starts_with("multipart/")
        });
    let (body, bytes) = if multipart {
        (body, Bytes::new())
    } else {
        let bytes = axum::body::to_bytes(body, MAX_REQUEST_BODY_BYTES)
            .await
            .map_err(|error| {
                let status = if error.to_string().contains("length limit") {
                    StatusCode::PAYLOAD_TOO_LARGE
                } else {
                    StatusCode::BAD_REQUEST
                };
                body_read_error(status, error)
            })?;
        (Body::from(bytes.clone()), bytes)
    };
    let context = KeyContext {
        method: parts.method.as_str().to_owned(),
        path,
        query,
        headers: parts.headers.clone(),
        body: bytes,
        login_user: parts.extensions.get::<LoginUser>().cloned(),
        client_ip,
    };
    Ok((Request::from_parts(parts, body), context))
}

#[cfg(test)]
mod tests {
    use axum::http::Method;

    use super::*;

    fn user(id: i64, user_type: i16) -> LoginUser {
        LoginUser {
            id,
            user_type,
            tenant_id: 1,
            scopes: Vec::new(),
            expires_time: chrono::NaiveDateTime::default(),
            info: Vec::new(),
            visit_tenant_id: None,
        }
    }

    fn context(method: Method, uri: &str, content_type: &str, body: &str) -> KeyContext {
        let mut builder = Request::builder().method(method).uri(uri);
        if !content_type.is_empty() {
            builder = builder.header(CONTENT_TYPE, content_type);
        }
        let request = builder.body(Body::from(body.to_owned())).unwrap();
        futures_util::FutureExt::now_or_never(capture(request))
            .expect("读取内存请求体不会挂起")
            .unwrap()
            .1
    }

    fn json_context(body: &str) -> KeyContext {
        context(Method::POST, "/a/b?x=1", "application/json", body)
    }

    #[test]
    fn default_key_is_md5_hex_and_ignores_json_layout() {
        let one = json_context(r#"{"a": 1, "b": {"d": [1, 2], "c": "x"}}"#);
        let two = json_context(r#"{"b":{"c":"x","d":[1,2]},"a":1}"#);
        let key = KeyResolver::Default.resolve(&one);
        assert_eq!(key.len(), 32);
        assert!(key.chars().all(|c| c.is_ascii_hexdigit()));
        assert_eq!(key, KeyResolver::Default.resolve(&two));
        // 值不同、路径不同、方法不同、查询不同都换键
        let other = json_context(r#"{"a":2,"b":{"c":"x","d":[1,2]}}"#);
        assert_ne!(key, KeyResolver::Default.resolve(&other));
        let path = context(Method::POST, "/a/c?x=1", "application/json", "{}");
        let get = context(Method::GET, "/a/b?x=1", "application/json", "{}");
        let query = context(Method::POST, "/a/b?x=2", "application/json", "{}");
        let base = context(Method::POST, "/a/b?x=1", "application/json", "{}");
        let keys: Vec<_> = [&path, &get, &query, &base]
            .iter()
            .map(|context| KeyResolver::Default.resolve(context))
            .collect();
        for (index, key) in keys.iter().enumerate() {
            assert_eq!(
                keys.iter().filter(|other| *other == key).count(),
                1,
                "{index}"
            );
        }
    }

    #[test]
    fn query_and_form_are_order_insensitive() {
        let one = context(Method::GET, "/a?x=1&y=2", "", "");
        let two = context(Method::GET, "/a?y=2&x=1", "", "");
        assert_eq!(
            KeyResolver::Default.resolve(&one),
            KeyResolver::Default.resolve(&two)
        );
        let one = context(
            Method::POST,
            "/a",
            "application/x-www-form-urlencoded",
            "x=1&y=a%20b",
        );
        let two = context(
            Method::POST,
            "/a",
            "application/x-www-form-urlencoded",
            "y=a+b&x=1",
        );
        assert_eq!(
            KeyResolver::Default.resolve(&one),
            KeyResolver::Default.resolve(&two)
        );
    }

    #[test]
    fn multipart_body_is_ignored_and_not_buffered() {
        let one = context(Method::POST, "/f", "multipart/form-data; boundary=a", "aaa");
        let two = context(Method::POST, "/f", "multipart/form-data; boundary=b", "bbb");
        assert!(one.body().is_empty());
        assert_eq!(
            KeyResolver::Default.resolve(&one),
            KeyResolver::Default.resolve(&two)
        );
    }

    #[test]
    fn user_client_ip_and_node_extend_the_default_key() {
        let mut context = json_context("{}");
        let default = KeyResolver::Default.resolve(&context);

        let anonymous = KeyResolver::User.resolve(&context);
        context.login_user = Some(user(1, 2));
        let one = KeyResolver::User.resolve(&context);
        context.login_user = Some(user(1, 1));
        let other_type = KeyResolver::User.resolve(&context);
        context.login_user = Some(user(11, 2));
        let other_id = KeyResolver::User.resolve(&context);
        let all = [&default, &anonymous, &one, &other_type, &other_id];
        for key in all {
            assert_eq!(key.len(), 32);
            assert_eq!(all.iter().filter(|other| **other == key).count(), 1);
        }

        context.client_ip = "10.0.0.1".to_owned();
        let ip_one = KeyResolver::ClientIp.resolve(&context);
        context.client_ip = "10.0.0.2".to_owned();
        let ip_two = KeyResolver::ClientIp.resolve(&context);
        assert_ne!(ip_one, ip_two);
        assert_ne!(ip_one, default);

        let node = KeyResolver::ServerNode.resolve(&context);
        assert_eq!(node, KeyResolver::ServerNode.resolve(&context));
        assert_ne!(node, default);
        assert!(server_node().ends_with(&format!("@{}", std::process::id())));
    }

    #[test]
    fn expression_uses_closure_result_verbatim() {
        let context = json_context(r#"{"mobile":"13800000000","n":7}"#);
        let by_json = KeyResolver::expression(|ctx| ctx.json_str("/mobile"));
        assert_eq!(by_json.resolve(&context), "13800000000");
        let by_number = KeyResolver::expression(|ctx| ctx.json_str("/n"));
        assert_eq!(by_number.resolve(&context), "7");
        let by_query = KeyResolver::expression(|ctx| ctx.query("x").map(str::to_owned));
        assert_eq!(by_query.resolve(&context), "1");
        let missing = KeyResolver::expression(|ctx| ctx.json_str("/none"));
        assert_eq!(missing.resolve(&context), "null");
    }
}
