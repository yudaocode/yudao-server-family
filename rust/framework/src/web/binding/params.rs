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

    /// Spring 先按属性名排序，再用下标项覆盖同名数组。空下标交给 all 的 name[] 回退。
    pub(crate) fn indexed(&self, name: &str) -> std::collections::BTreeMap<&str, Vec<&str>> {
        let mut result = std::collections::BTreeMap::<_, Vec<_>>::new();
        let prefix = format!("{name}[");
        for (key, value) in &self.pairs {
            if let Some(index) = key.strip_prefix(&prefix).and_then(|s| s.strip_suffix(']'))
                && !index.is_empty()
                && !index.contains(['[', ']'])
            {
                result.entry(index).or_default().push(value.as_str());
            }
        }
        result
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
    /// `请求参数类型错误:Method parameter '{name}': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Long'; For input string: "…"`
    /// （十六进制带 ` under radix 16`；多个值时类型为 `java.lang.String[]`）。
    /// 多个值时只取第一个（`ArrayToObjectConverter`）。
    pub fn required_long(&self, name: &str) -> Result<i64> {
        self.optional_long(name)?
            .ok_or_else(|| Error::missing_param(name))
    }

    /// 可选的数字参数，规则同 [`Self::required_long`]。
    pub fn optional_long(&self, name: &str) -> Result<Option<i64>> {
        self.number(name, "java.lang.Long", i64::from_str_radix)
    }

    /// 对应 `@RequestParam("name") Integer name`，规则同 [`Self::required_long`]，超出 `int` 范围为类型错误。
    pub fn required_int(&self, name: &str) -> Result<i32> {
        self.number(name, "java.lang.Integer", i32::from_str_radix)?
            .ok_or_else(|| Error::missing_param(name))
    }

    fn number<T: std::str::FromStr>(
        &self,
        name: &str,
        target: &str,
        parse_radix: fn(&str, u32) -> std::result::Result<T, std::num::ParseIntError>,
    ) -> Result<Option<T>> {
        let values = self.all(name);
        let Some(raw) = values.first().copied() else {
            return Ok(None);
        };
        parse_java_integer(raw, parse_radix).map_err(|cause| {
            let source = if values.len() > 1 {
                "java.lang.String[]"
            } else {
                "java.lang.String"
            };
            type_mismatch(name, source, target, &cause)
        })
    }

    /// `@RequestParam(defaultValue = ...) Integer`：重复参数先转首项，字面空串取默认值；
    /// 首项仅含空白时，Spring 在数组转数字未得到结果后用逗号拼接的值重试。
    pub fn integer_or(&self, name: &str, default: i32) -> Result<i32> {
        let values = self.all(name);
        let Some(&first) = values.first() else {
            return Ok(default);
        };
        if first.is_empty() {
            return Ok(default);
        }
        let parse = |raw: &str| {
            parse_java_integer(raw, i32::from_str_radix).map_err(|cause| {
                type_mismatch(
                    name,
                    super::super::page::source_type(values.len()),
                    "java.lang.Integer",
                    &cause,
                )
            })
        };
        match parse(first)? {
            Some(value) => Ok(value),
            None if values.len() > 1 => Ok(parse(&values.join(","))?.unwrap_or(default)),
            None => Ok(default),
        }
    }

    /// 对应 `@RequestParam(required = false) Boolean name`：Spring `StringToBooleanConverter`，
    /// trim 后为空视同缺失；true/on/yes/1 与 false/off/no/0（忽略大小写）；其余为
    /// `请求参数类型错误:Method parameter '{name}': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Boolean'; Invalid boolean value […]`。
    /// 多个值时只取第一个；它不合法时 Spring 改用 `CustomBooleanEditor`，提示里是全部值用 `,` 连接。
    pub fn optional_bool(&self, name: &str) -> Result<Option<bool>> {
        let values = self.all(name);
        let Some(raw) = values.first() else {
            return Ok(None);
        };
        match raw.trim().to_ascii_lowercase().as_str() {
            "" => Ok(None),
            "true" | "on" | "yes" | "1" => Ok(Some(true)),
            "false" | "off" | "no" | "0" => Ok(Some(false)),
            _ => Err(type_mismatch(
                name,
                super::super::page::source_type(values.len()),
                "java.lang.Boolean",
                &format!("Invalid boolean value [{}]", values.join(",")),
            )),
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
    ///
    /// 转换失败：单个值时 Spring 的类型转换回退为把整个原值转 `Long`，提示是整串（去掉全部空白）转
    /// `java.util.List` 失败（`ids=1, x ,2` 为 `For input string: "1,x,2"`）；多个值时为失败的那一个值。
    pub fn required_long_list(&self, name: &str) -> Result<Vec<Option<i64>>> {
        let values = self.all(name);
        let parts: Vec<&str> = match values.as_slice() {
            [] => return Err(Error::missing_param(name)),
            [""] => Vec::new(),
            [single] => single.split(',').map(str::trim).collect(),
            _ => values.iter().map(|value| value.trim()).collect(),
        };
        let converted: std::result::Result<Vec<_>, String> =
            parts.into_iter().map(parse_java_long).collect();
        converted.map_err(|cause| match values.as_slice() {
            [single] => {
                let cause = parse_java_long(single).err().unwrap_or(cause);
                type_mismatch(name, "java.lang.String", "java.util.List", &cause)
            }
            _ => type_mismatch(name, "java.lang.String[]", "java.util.List", &cause),
        })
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

/// `MethodArgumentTypeMismatchException` 的提示：`Method parameter '{name}': Failed to convert value of type
/// '{source}' to required type '{target}'; {cause}`。
fn type_mismatch(name: &str, source: &str, target: &str, cause: &str) -> Error {
    Error::bad_request(format!(
        "请求参数类型错误:Method parameter '{name}': Failed to convert value of type '{source}' to required type '{target}'; {cause}"
    ))
}

/// Spring `StringToNumberConverterFactory` + `NumberUtils.parseNumber` 转 `Long`：
/// 去掉全部空白后为空返回 `None`；`0x`/`0X`/`#`（可带 `-`）按 `Long.decode` 十六进制；其余按 `Long.valueOf`
/// 十进制（允许 `+`）。失败时返回 JDK 17 `NumberFormatException` 的消息（十六进制带 ` under radix 16`）。
fn parse_java_long(raw: &str) -> std::result::Result<Option<i64>, String> {
    parse_java_integer(raw, i64::from_str_radix)
}

fn parse_java_integer<T: std::str::FromStr>(
    raw: &str,
    parse_radix: fn(&str, u32) -> std::result::Result<T, std::num::ParseIntError>,
) -> std::result::Result<Option<T>, String> {
    let trimmed: String = raw
        .chars()
        .filter(|c| !crate::common::util::str::is_java_whitespace(*c))
        .collect();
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
    match hex {
        Some(digits) if digits.starts_with(['-', '+']) => {
            Err("Sign character in wrong position".to_owned())
        }
        Some(digits) => {
            // Long.decode 失败后按带符号的数字串重试，异常消息是这个数字串
            let text = if negative {
                format!("-{digits}")
            } else {
                digits.to_owned()
            };
            parse_radix(&text, 16)
                .map(Some)
                .map_err(|_| format!("For input string: \"{text}\" under radix 16"))
        }
        None => trimmed
            .parse::<T>()
            .map(Some)
            .map_err(|_| format!("For input string: \"{trimmed}\"")),
    }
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
    fn integer_param_with_default() {
        let bind = |query| {
            RequestParams::from_query(query)
                .integer_or("size", 10)
                .map_err(message)
        };
        for query in ["", "size=", "size=+", "size=&size=abc"] {
            assert_eq!(bind(query), Ok(10));
        }
        assert_eq!(bind("size=2&size=abc"), Ok(2));
        assert_eq!(bind("size=0x7fffffff"), Ok(i32::MAX));
        assert!(
            bind("size=2147483648")
                .unwrap_err()
                .contains("java.lang.Integer")
        );
        let error = bind("size=+&size=5").unwrap_err();
        assert!(error.contains("java.lang.String[]"));
        assert!(error.ends_with(r#"For input string: ",5""#));
    }

    #[test]
    fn required_int_rejects_overflow() {
        let int = |query: &str| {
            RequestParams::from_query(query)
                .required_int("status")
                .map_err(message)
        };
        assert_eq!(int("status=1"), Ok(1));
        assert_eq!(int("status=-2147483648&status=x"), Ok(i32::MIN));
        for query in ["", "status="] {
            assert_eq!(int(query), Err("请求参数缺失:status".to_owned()));
        }
        for value in ["2147483648", "-2147483649", "65537000000"] {
            assert_eq!(
                int(&format!("status={value}")),
                Err(format!(
                    "请求参数类型错误:Method parameter 'status': Failed to convert value of type 'java.lang.String' to required type 'java.lang.Integer'; For input string: \"{value}\""
                ))
            );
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
        let mismatch = |source: &str, target: &str, cause: &str| -> String {
            let name = if target == "java.util.List" {
                "ids"
            } else {
                "id"
            };
            format!(
                "请求参数类型错误:Method parameter '{name}': Failed to convert value of type '{source}' to required type '{target}'; {cause}"
            )
        };
        let long_mismatch =
            |cause: &str| Err(mismatch("java.lang.String", "java.lang.Long", cause));
        assert_eq!(long("id=%2B"), long_mismatch("For input string: \"+\""));
        assert_eq!(long("id=abc"), long_mismatch("For input string: \"abc\""));
        assert_eq!(
            long("id=0x1g"),
            long_mismatch("For input string: \"1g\" under radix 16")
        );
        assert_eq!(
            long("id=-%231g"),
            long_mismatch("For input string: \"-1g\" under radix 16")
        );
        assert_eq!(
            long("id=0x-1"),
            long_mismatch("Sign character in wrong position")
        );
        assert_eq!(long("id=-0x8000000000000000"), Ok(i64::MIN));
        assert_eq!(
            long("id=x&id=1"),
            Err(mismatch(
                "java.lang.String[]",
                "java.lang.Long",
                "For input string: \"x\""
            ))
        );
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
        assert_eq!(
            list("ids=1,a"),
            Err(mismatch(
                "java.lang.String",
                "java.util.List",
                "For input string: \"1,a\""
            ))
        );
        assert_eq!(
            list("ids=1,%20x%20,2"),
            Err(mismatch(
                "java.lang.String",
                "java.util.List",
                "For input string: \"1,x,2\""
            ))
        );
        assert_eq!(
            list("ids=1&ids=a"),
            Err(mismatch(
                "java.lang.String[]",
                "java.util.List",
                "For input string: \"a\""
            ))
        );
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
        for (query, source, value) in [
            ("flag=+x", "java.lang.String", " x"),
            ("flag=x&flag=true", "java.lang.String[]", "x,true"),
        ] {
            assert_eq!(
                flag(query),
                Err(format!(
                    "请求参数类型错误:Method parameter 'flag': Failed to convert value of type '{source}' to required type 'java.lang.Boolean'; Invalid boolean value [{value}]"
                ))
            );
        }
        let mut params = RequestParams::from_query("flag=yes");
        params.append("flag".into(), "false".into());
        assert_eq!(
            params.optional_bool("flag").map_err(message),
            Ok(Some(true))
        );
    }
}
