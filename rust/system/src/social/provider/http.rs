//! 各平台共用的协议客户端：HTTP 请求、查询串与授权地址拼接、fastjson 风格的取值，以及平台错误的本地文案。

use std::time::Duration;

use serde_json::{Map, Value};

use super::{AuthError, Source};

const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(30);

/// 平台错误码的最大长度。
const PLATFORM_CODE_MAX_CHARS: usize = 64;

/// 各平台共用的 HTTP 客户端：不跟随重定向，带超时。
#[derive(Clone)]
pub(crate) struct SocialHttp {
    client: reqwest::Client,
    base_override: Option<String>,
}

impl SocialHttp {
    pub(crate) fn new() -> Result<Self, reqwest::Error> {
        let client = reqwest::Client::builder()
            .connect_timeout(CONNECT_TIMEOUT)
            .timeout(REQUEST_TIMEOUT)
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        Ok(Self {
            client,
            base_override: None,
        })
    }

    /// 测试用：所有请求改发到 `base`（如 `http://127.0.0.1:8080`），路径与查询串不变，`Host` 头保留原域名。
    pub(crate) fn with_base_override(mut self, base: Option<String>) -> Self {
        self.base_override = base.map(|base| base.trim_end_matches('/').to_string());
        self
    }

    pub(super) async fn send(
        &self,
        source: Source,
        method: reqwest::Method,
        host: &str,
        path_and_query: &str,
        headers: &[(&str, &str)],
        json_body: Option<String>,
    ) -> Result<Map<String, Value>, AuthError> {
        let mut request = match &self.base_override {
            Some(base) => self
                .client
                .request(method, format!("{base}{path_and_query}"))
                .header(reqwest::header::HOST, host),
            None => self
                .client
                .request(method, format!("https://{host}{path_and_query}")),
        };
        for (name, value) in headers {
            request = request.header(*name, *value);
        }
        if let Some(body) = json_body {
            request = request
                .header(reqwest::header::CONTENT_TYPE, "application/json")
                .body(body);
        }
        let text = match request.send().await {
            Ok(response) => response.text().await,
            Err(error) => Err(error),
        }
        .map_err(|error| {
            tracing::warn!(
                source = source.name(),
                error = %describe(error),
                "[social] 请求社交平台失败"
            );
            AuthError::failure("请求社交平台失败", source)
        })?;
        match serde_json::from_str::<Value>(&text) {
            Ok(Value::Object(object)) => Ok(object),
            _ => {
                tracing::warn!(
                    source = source.name(),
                    length = text.len(),
                    "[social] 社交平台的响应不是 JSON 对象"
                );
                Err(AuthError::failure("社交平台响应不是合法的 JSON", source))
            }
        }
    }
}

/// 错误链拼成一行，先去掉请求地址（查询串含密钥、令牌与授权码）。
fn describe(error: reqwest::Error) -> String {
    let error = error.without_url();
    let mut message = error.to_string();
    let mut source = std::error::Error::source(&error);
    while let Some(cause) = source {
        message.push_str(": ");
        message.push_str(&cause.to_string());
        source = cause.source();
    }
    message
}

/// 服务端请求的查询串（编码）。
pub(super) fn query(path: &str, params: &[(&str, &str)]) -> String {
    let mut serializer = form_urlencoded::Serializer::new(String::new());
    for (key, value) in params {
        serializer.append_pair(key, value);
    }
    format!("{path}?{}", serializer.finish())
}

/// JustAuth `UrlBuilder#build()`：按添加顺序拼接，`None` 输出为 `key=`，不编码。
pub(super) fn build_url(base: &str, params: &[(&str, Option<String>)]) -> String {
    let separator = if base.contains('?') { '&' } else { '?' };
    let params: Vec<String> = params
        .iter()
        .map(|(key, value)| format!("{key}={}", value.as_deref().unwrap_or_default()))
        .collect();
    format!("{base}{separator}{}", params.join("&"))
}

pub(super) fn encode(value: &str) -> String {
    form_urlencoded::byte_serialize(value.as_bytes()).collect()
}

/// JustAuth `GlobalAuthUtils.urlEncode`：在 `URLEncoder` 的结果上把 `+`、`*` 也写成百分号编码。
pub(super) fn url_encode(value: &str) -> String {
    encode(value).replace('+', "%20").replace('*', "%2A")
}

/// fastjson `getString`：字符串原样，其它标量转文本，`null`/缺失为 `None`。
pub(super) fn get_string(object: &Map<String, Value>, key: &str) -> Option<String> {
    match object.get(key)? {
        Value::Null => None,
        Value::String(text) => Some(text.clone()),
        other => Some(other.to_string()),
    }
}

/// fastjson `getIntValue`：数字取整数部分，数字文本解析，其它为 0。
pub(super) fn get_int(object: &Map<String, Value>, key: &str) -> i32 {
    match object.get(key) {
        Some(Value::Number(number)) => number
            .as_i64()
            .or_else(|| number.as_f64().map(|value| value as i64))
            .map_or(0, |value| value as i32),
        Some(Value::String(text)) => text.trim().parse().unwrap_or(0),
        _ => 0,
    }
}

/// 平台返回的错误：只给本地文案与平台错误码，不带平台的 `message`/`errmsg` 原文（其中有 hint、调用方 IP、
/// 请求编号等）。错误码只保留由字母、数字与 `.`、`_`、`-` 组成且不超过 [`PLATFORM_CODE_MAX_CHARS`] 的。
pub(super) fn platform_error(code: Option<&str>) -> String {
    match code.filter(|code| is_platform_code(code)) {
        Some(code) => format!("社交平台返回错误（错误码 {code}）"),
        None => "社交平台返回错误".to_string(),
    }
}

fn is_platform_code(code: &str) -> bool {
    !code.is_empty()
        && code.len() <= PLATFORM_CODE_MAX_CHARS
        && code
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_encode_matches_justauth() {
        assert_eq!(
            url_encode("https://example.com/c*b~?q=*&r=~ x"),
            "https%3A%2F%2Fexample.com%2Fc%2Ab%7E%3Fq%3D%2A%26r%3D%7E%20x"
        );
        assert_eq!(url_encode("a+b-._/中"), "a%2Bb-._%2F%E4%B8%AD");
    }

    #[test]
    fn url_builder_matches_justauth() {
        assert_eq!(
            build_url("https://a/b", &[("x", Some("1".into())), ("y", None)]),
            "https://a/b?x=1&y="
        );
        assert_eq!(
            build_url("https://a/b?x=1", &[("scope", Some("all".into()))]),
            "https://a/b?x=1&scope=all"
        );
        assert_eq!(
            query("/p", &[("code", "a b&c"), ("k", "中")]),
            "/p?code=a+b%26c&k=%E4%B8%AD"
        );
    }

    #[test]
    fn platform_error_keeps_only_code() {
        assert_eq!(
            platform_error(Some("40029")),
            "社交平台返回错误（错误码 40029）"
        );
        assert_eq!(
            platform_error(Some("Forbidden.AccessDenied_x-1")),
            "社交平台返回错误（错误码 Forbidden.AccessDenied_x-1）"
        );
        // 错误码里混入自由文本、过长或缺失：只给本地文案
        assert_eq!(
            platform_error(Some("invalid code, hint: [abc]")),
            "社交平台返回错误"
        );
        assert_eq!(platform_error(Some("错误")), "社交平台返回错误");
        assert_eq!(platform_error(Some(&"a".repeat(65))), "社交平台返回错误");
        assert_eq!(platform_error(Some("")), "社交平台返回错误");
        assert_eq!(platform_error(None), "社交平台返回错误");
    }

    #[test]
    fn fastjson_getters() {
        let object = serde_json::json!({"a": 1, "b": "2", "c": 3.9, "d": null, "e": true})
            .as_object()
            .unwrap()
            .clone();
        assert_eq!(get_string(&object, "a").as_deref(), Some("1"));
        assert_eq!(get_string(&object, "d"), None);
        assert_eq!(get_string(&object, "e").as_deref(), Some("true"));
        assert_eq!(get_int(&object, "b"), 2);
        assert_eq!(get_int(&object, "c"), 3);
        assert_eq!(get_int(&object, "missing"), 0);
    }
}
