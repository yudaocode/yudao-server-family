use std::convert::Infallible;

use axum::extract::FromRequestParts;
use axum::http::request::Parts;

use crate::error::{Error, Result};

/// 查询字符串参数，对应 Java 方法参数上的 `@RequestParam`。
///
/// 按 `application/x-www-form-urlencoded` 解码（`+` 为空格、百分号编码按 UTF-8）。
/// 同名参数出现多次时，按 Spring 把 `String[]` 转成 `String` 的规则用 `,` 连接。
#[derive(Debug, Default)]
pub struct RequestParams {
    pairs: Vec<(String, String)>,
}

impl RequestParams {
    pub fn from_query(query: &str) -> Self {
        Self {
            pairs: form_urlencoded::parse(query.as_bytes())
                .map(|(key, value)| (key.into_owned(), value.into_owned()))
                .collect(),
        }
    }

    /// 对应 `@RequestParam("name") String name`（`required = true`）。
    ///
    /// 参数不存在时返回 `请求参数缺失:{name}`；`?name=` 与 `?name` 得到空字符串，与 Spring 一致。
    pub fn required(&self, name: &str) -> Result<String> {
        self.optional(name)
            .ok_or_else(|| Error::missing_param(name))
    }

    /// 对应 `@RequestParam(value = "name", required = false) String name`。
    pub fn optional(&self, name: &str) -> Option<String> {
        let mut values = self
            .pairs
            .iter()
            .filter(|(key, _)| key == name)
            .map(|(_, value)| value.as_str())
            .peekable();
        values.peek()?;
        Some(values.collect::<Vec<_>>().join(","))
    }
}

impl<S: Send + Sync> FromRequestParts<S> for RequestParams {
    type Rejection = Infallible;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        Ok(Self::from_query(parts.uri.query().unwrap_or_default()))
    }
}

#[cfg(test)]
mod tests {
    use super::RequestParams;
    use crate::error::Error;

    fn required(query: &str) -> Result<String, String> {
        RequestParams::from_query(query)
            .required("name")
            .map_err(|error| match error {
                Error::Service { msg, .. } => msg.into_owned(),
                Error::Internal(source) => source.to_string(),
            })
    }

    #[test]
    fn missing_param() {
        assert_eq!(required(""), Err("请求参数缺失:name".to_owned()));
        assert_eq!(required("other=1"), Err("请求参数缺失:name".to_owned()));
        assert_eq!(required("Name=1"), Err("请求参数缺失:name".to_owned()));
    }

    #[test]
    fn empty_value_is_present() {
        assert_eq!(required("name="), Ok(String::new()));
        assert_eq!(required("name"), Ok(String::new()));
    }

    #[test]
    fn decodes_percent_and_plus() {
        assert_eq!(
            required("name=%E8%8A%8B%E9%81%93+%E6%BA%90%E7%A0%81"),
            Ok("芋道 源码".to_owned())
        );
        assert_eq!(required("name=a%2Bb%26c"), Ok("a+b&c".to_owned()));
    }

    #[test]
    fn repeated_values_join_with_comma() {
        assert_eq!(required("name=a&x=1&name=b"), Ok("a,b".to_owned()));
    }
}
