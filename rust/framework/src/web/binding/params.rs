use std::convert::Infallible;

use axum::extract::FromRequestParts;
use axum::http::request::Parts;
use serde::de::DeserializeOwned;

use crate::common::exception::{Error, Result};
use crate::common::util::str::trim_space_and_c0_controls;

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
        let values = self.all(name);
        if values.is_empty() {
            return None;
        }
        Some(values.join(","))
    }

    /// 某个参数的全部原始值（不连接），用于 `List<Long>` 这类集合参数。
    ///
    /// `name` 完全不存在时回退读取 `name[]`，对应 Spring 6.2
    /// `RequestParamMethodArgumentResolver#resolveName`；两者都有时只用 `name`。
    pub fn all(&self, name: &str) -> Vec<&str> {
        let exact = self.values_of(name);
        if !exact.is_empty() {
            return exact;
        }
        self.values_of(&format!("{name}[]"))
    }

    fn values_of(&self, key: &str) -> Vec<&str> {
        self.pairs
            .iter()
            .filter(|(candidate, _)| candidate == key)
            .map(|(_, value)| value.as_str())
            .collect()
    }

    /// 对应 `@RequestParam("name") Long name`：数字参数。
    ///
    /// 按 Spring `NumberUtils.parseNumber` 去掉全部空白；`0x`/`#` 前缀按十六进制。
    /// 去空白后为空时视同缺失（`请求参数缺失:{name}`），格式错误时为
    /// `请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "…"`。
    /// 多个值时只取第一个（`ArrayToObjectConverter`）。
    pub fn required_long(&self, name: &str) -> Result<i64> {
        self.optional_long(name)?
            .ok_or_else(|| Error::missing_param(name))
    }

    /// 可选的数字参数，规则同 [`Self::required_long`]。
    pub fn optional_long(&self, name: &str) -> Result<Option<i64>> {
        let Some(raw) = self.all(name).first().copied() else {
            return Ok(None);
        };
        parse_java_long(raw)
    }

    /// 对应 `@RequestParam(required = false) Boolean name`：Spring `StringToBooleanConverter`，
    /// trim 后为空视同缺失；true/on/yes/1 与 false/off/no/0（忽略大小写）；其余为
    /// `请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value '…'`。
    /// 多个值时只取第一个。
    pub fn optional_bool(&self, name: &str) -> Result<Option<bool>> {
        let Some(raw) = self.all(name).first().copied() else {
            return Ok(None);
        };
        match raw.trim().to_ascii_lowercase().as_str() {
            "" => Ok(None),
            "true" | "on" | "yes" | "1" => Ok(Some(true)),
            "false" | "off" | "no" | "0" => Ok(Some(false)),
            _ => Err(Error::bad_request(format!(
                "请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value '{raw}'"
            ))),
        }
    }

    /// 追加一个参数值（排在已有值之后），用于合并 multipart 表单字段：Servlet
    /// `getParameterValues` 查询串的值在前。
    pub fn append(&mut self, name: String, value: String) {
        self.pairs.push((name, value));
    }

    /// 对应 `@RequestParam("ids") List<Long> ids`，成员保留 `null`：
    /// - 单个值走 Spring `StringToCollectionConverter`：`commaDelimitedListToStringArray` 拆分（空串得到空列表），
    ///   每段 `trim` 后按 `Long` 转换，空段得到 `null`（`ids=,` 是 `[null, null]`，`ids=1,,2` 是 `[1, null, 2]`）；
    /// - 多个值走 `ArrayToCollectionConverter`：逐个转换，空值得到 `null`。
    ///
    /// 空列表与 `null` 成员在 Java 各业务里的结果不同（`selectByIds` 遇空列表拼出 `IN ()` 报系统异常，
    /// `deleteByIds` 遇空列表直接返回；`IN (null)` 匹配不到行），调用方按对应的 Java 方法处理，
    /// 可用 [`crate::db::select_ids`]、[`crate::db::present_ids`]。
    pub fn required_long_list(&self, name: &str) -> Result<Vec<Option<i64>>> {
        let values = self.all(name);
        let parts: Vec<&str> = match values.as_slice() {
            [] => return Err(Error::missing_param(name)),
            [""] => Vec::new(),
            [single] => single.split(',').map(str::trim).collect(),
            _ => values.iter().map(|value| value.trim()).collect(),
        };
        parts.into_iter().map(parse_java_long).collect()
    }

    /// 对应 `@RequestParam("name") List<String> name`：单个值按 `,` 拆分并逐段 `String#trim`（Spring
    /// `StringToCollectionConverter`，空串得到空列表）；多个值逐个原样使用（`ArrayToCollectionConverter`）。
    pub fn required_string_list(&self, name: &str) -> Result<Vec<String>> {
        let values = self.all(name);
        match values.as_slice() {
            [] => Err(Error::missing_param(name)),
            [""] => Ok(Vec::new()),
            [single] => Ok(single
                .split(',')
                .map(|part| trim_space_and_c0_controls(part).to_owned())
                .collect()),
            _ => Ok(values.iter().map(|value| (*value).to_owned()).collect()),
        }
    }

    /// 绑定到查询对象，对应 Spring 把查询参数绑定到 `@Valid` VO。
    ///
    /// 同名参数先按 `,` 连接；空字符串按缺失处理（Spring 把空串转为 `null`）。
    /// 类型不匹配时返回 `请求参数不正确:{字段}`。
    pub fn bind<T: DeserializeOwned>(&self) -> Result<T> {
        let mut keys: Vec<&str> = Vec::new();
        for (key, _) in &self.pairs {
            if !keys.contains(&key.as_str()) {
                keys.push(key);
            }
        }
        let mut serializer = form_urlencoded::Serializer::new(String::new());
        for key in keys {
            if let Some(value) = self.optional(key).filter(|value| !value.is_empty()) {
                serializer.append_pair(key, &value);
            }
        }
        let query = serializer.finish();
        let deserializer =
            serde_urlencoded::Deserializer::new(form_urlencoded::parse(query.as_bytes()));
        serde_path_to_error::deserialize(deserializer).map_err(|error| {
            let path = error.path().to_string();
            Error::invalid_param(&format!("{path} 类型不正确"))
        })
    }
}

/// Spring `StringToNumberConverterFactory` + `NumberUtils.parseNumber` 转 `Long`：
/// 去掉全部空白后为空返回 `None`；`0x`/`0X`/`#`（可带 `-`）按十六进制；其余按十进制（允许 `+`）。
fn parse_java_long(raw: &str) -> Result<Option<i64>> {
    let trimmed: String = raw.chars().filter(|c| !c.is_whitespace()).collect();
    if trimmed.is_empty() {
        return Ok(None);
    }
    let (negative, body) = match trimmed.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, trimmed.as_str()),
    };
    let hex = body
        .strip_prefix("0x")
        .or_else(|| body.strip_prefix("0X"))
        .or_else(|| body.strip_prefix('#'));
    let parsed = match hex {
        Some(digits) if !digits.starts_with(['-', '+']) => {
            let text = if negative {
                format!("-{digits}")
            } else {
                digits.to_owned()
            };
            i64::from_str_radix(&text, 16).ok()
        }
        Some(_) => None,
        None => trimmed.parse::<i64>().ok(),
    };
    parsed.map(Some).ok_or_else(|| {
        Error::bad_request(format!(
            "请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"{trimmed}\""
        ))
    })
}

/// Servlet `getParameterValues` 的参数来源：查询串，加上 `application/x-www-form-urlencoded`
/// 请求体（查询串的值在前）。用于 Java 用 `@RequestParam` 接收 POST 参数的接口。
pub struct ServletParams(pub RequestParams);

impl<S: Send + Sync> axum::extract::FromRequest<S> for ServletParams {
    type Rejection = Error;

    async fn from_request(
        request: axum::extract::Request,
        state: &S,
    ) -> Result<Self, Self::Rejection> {
        let mut params = RequestParams::from_query(request.uri().query().unwrap_or_default());
        let is_form = request
            .headers()
            .get(axum::http::header::CONTENT_TYPE)
            .and_then(|value| value.to_str().ok())
            .is_some_and(|value| {
                value.split(';').next().is_some_and(|mime| {
                    mime.trim()
                        .eq_ignore_ascii_case("application/x-www-form-urlencoded")
                })
            });
        if is_form {
            let body = axum::body::Bytes::from_request(request, state)
                .await
                .map_err(|error| crate::web::body_read_error(error.status(), &error))?;
            params.pairs.extend(
                form_urlencoded::parse(&body)
                    .map(|(key, value)| (key.into_owned(), value.into_owned())),
            );
        }
        Ok(Self(params))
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
    use crate::common::exception::Error;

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

    /// Spring 6.2 `RequestParamMethodArgumentResolver`：`name` 不存在时读 `name[]`，两者都有只用 `name`。
    #[test]
    fn bracket_fallback() {
        assert_eq!(required("name%5B%5D=a&name%5B%5D=b"), Ok("a,b".to_owned()));
        assert_eq!(required("name[]=x&name=y"), Ok("y".to_owned()));
        let params = RequestParams::from_query("ids[]=1&ids[]=2");
        assert_eq!(
            params.required_long_list("ids").unwrap(),
            vec![Some(1), Some(2)]
        );
        assert_eq!(params.required_long("ids").unwrap(), 1);
    }

    fn message(error: Error) -> String {
        match error {
            Error::Service { msg, .. } => msg.into_owned(),
            Error::Internal(source) => source.to_string(),
        }
    }

    #[test]
    fn long_param_follows_spring() {
        let long = |query: &str| {
            RequestParams::from_query(query)
                .required_long("id")
                .map_err(message)
        };
        assert_eq!(long("id=+5"), Ok(5));
        assert_eq!(long("id=010"), Ok(10));
        assert_eq!(long("id=0x1F"), Ok(31));
        assert_eq!(long("id=%231F"), Ok(31));
        assert_eq!(long("id=1+2"), Ok(12));
        assert_eq!(long("id=1&id=2"), Ok(1));
        assert_eq!(long("id="), Err("请求参数缺失:id".to_owned()));
        assert_eq!(
            long("id=+"),
            Err("请求参数缺失:id".to_owned()),
            "+ 解码为空格"
        );
        assert_eq!(long("id=%2B"), Err("请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"+\"".to_owned()));
        assert_eq!(long("id=abc"), Err("请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"abc\"".to_owned()));
        let list = |query: &str| {
            RequestParams::from_query(query)
                .required_long_list("ids")
                .map_err(message)
        };
        assert_eq!(list("ids=1,%202"), Ok(vec![Some(1), Some(2)]));
        assert_eq!(list("ids="), Ok(vec![]), "空串是空列表");
        assert_eq!(list("ids=,"), Ok(vec![None, None]), "逗号分出两个 null");
        assert_eq!(list("ids=1,,2"), Ok(vec![Some(1), None, Some(2)]));
        assert_eq!(list("ids=1&ids=&ids=2"), Ok(vec![Some(1), None, Some(2)]));
        assert_eq!(list("ids=1&ids=2"), Ok(vec![Some(1), Some(2)]));
        assert_eq!(list("x=1"), Err("请求参数缺失:ids".to_owned()));
        assert_eq!(list("ids=1,a"), Err("请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: \"a\"".to_owned()));
    }

    #[test]
    fn bool_param_follows_spring() {
        let flag = |query: &str| {
            RequestParams::from_query(query)
                .optional_bool("flag")
                .map_err(message)
        };
        assert_eq!(flag(""), Ok(None));
        assert_eq!(flag("flag=+"), Ok(None));
        assert_eq!(flag("flag=TRUE"), Ok(Some(true)));
        assert_eq!(flag("flag=on&flag=0"), Ok(Some(true)));
        assert_eq!(flag("flag=0"), Ok(Some(false)));
        assert_eq!(flag("flag[]=no"), Ok(Some(false)));
        assert_eq!(flag("flag=x"), Err("请求参数类型错误:Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value 'x'".to_owned()));
        let mut params = RequestParams::from_query("flag=yes");
        params.append("flag".into(), "false".into());
        assert_eq!(
            params.optional_bool("flag").map_err(message),
            Ok(Some(true))
        );
    }
}
