//! 分页与查询对象的参数绑定，对应 Java `PageParam`、`PageResult`、`SortablePageParam`
//! 与 Spring 把查询参数绑定到 VO（`ModelAttributeMethodProcessor`）的规则。
//!
//! 查询对象的字段由各 handler 用 [`RequestParams`] 的 `prop_*` 方法逐个读取：
//! 非字符串字段的空串按 `null` 处理；类型不匹配时返回
//! `请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type '…' for property '…'; For input string: "…"`。

use chrono::{NaiveDate, NaiveDateTime};
use sea_orm::{ConnectionTrait, EntityTrait, FromQueryResult, PaginatorTrait, QuerySelect, Select};
use serde::Serialize;

use super::jackson;
use super::params::RequestParams;
use crate::error::{Error, Result};
use crate::util::json::JsonLong;

/// Java `PageParam`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PageParam {
    pub page_no: u64,
    pub page_size: u64,
}

impl PageParam {
    /// Java `PageParam.PAGE_SIZE_NONE`（-1）：不分页、查全部。请求参数不会绑定出这个值（`pageSize`
    /// 校验 1..200），只由 [`PageParam::without_paging`] 设置。
    pub const PAGE_SIZE_NONE: u64 = 0;

    /// 导出接口在校验分页参数之后调用 `setPageSize(PAGE_SIZE_NONE)`，沿用分页查询的条件与排序查全部。
    pub fn without_paging(self) -> Self {
        Self {
            page_no: 1,
            page_size: Self::PAGE_SIZE_NONE,
        }
    }
}

impl Default for PageParam {
    fn default() -> Self {
        Self {
            page_no: 1,
            page_size: 10,
        }
    }
}

/// Java `PageResult<T>`：`{total, list}`。
#[derive(Debug, Serialize)]
pub struct PageResult<T> {
    pub total: JsonLong,
    pub list: Vec<T>,
}

impl<T> PageResult<T> {
    pub fn new(list: Vec<T>, total: u64) -> Self {
        Self {
            total: JsonLong(i64::try_from(total).unwrap_or(i64::MAX)),
            list,
        }
    }

    pub fn empty() -> Self {
        Self::new(Vec::new(), 0)
    }

    pub fn map<U>(self, f: impl FnMut(T) -> U) -> PageResult<U> {
        PageResult {
            total: self.total,
            list: self.list.into_iter().map(f).collect(),
        }
    }
}

/// 执行分页查询：先 `COUNT`，为 0 时不再查列表（MyBatis-Plus 分页插件的行为）。
/// [`PageParam::PAGE_SIZE_NONE`] 时查全部，总数取列表长度（`BaseMapperX#selectPage`）。
pub async fn paginate<E, C>(
    select: Select<E>,
    db: &C,
    page: PageParam,
) -> Result<PageResult<E::Model>>
where
    E: EntityTrait,
    E::Model: FromQueryResult + Sized + Send + Sync,
    C: ConnectionTrait,
{
    if page.page_size == PageParam::PAGE_SIZE_NONE {
        let list = select.all(db).await?;
        let total = list.len() as u64;
        return Ok(PageResult::new(list, total));
    }
    let total = select.clone().count(db).await?;
    if total == 0 {
        return Ok(PageResult::empty());
    }
    let list = select
        .offset((page.page_no - 1) * page.page_size)
        .limit(page.page_size)
        .all(db)
        .await?;
    Ok(PageResult::new(list, total))
}

fn type_mismatch(property: &str, java_type: &str, value: &str) -> Error {
    Error::invalid_param(&format!(
        "Failed to convert property value of type 'java.lang.String' to required type '{java_type}' for property '{property}'; For input string: \"{value}\""
    ))
}

/// Spring 绑定错误里来源值的类型：同名参数有多个时为数组。
fn source_type(count: usize) -> &'static str {
    if count > 1 {
        "java.lang.String[]"
    } else {
        "java.lang.String"
    }
}

/// Spring `NumberUtils.parseNumber` 的十进制部分：去掉全部空白。
fn parse_integer<T: std::str::FromStr>(raw: &str) -> std::result::Result<Option<T>, String> {
    let trimmed: String = raw.chars().filter(|c| !c.is_whitespace()).collect();
    if trimmed.is_empty() {
        return Ok(None);
    }
    trimmed.parse::<T>().map(Some).map_err(|_| trimmed)
}

impl RequestParams {
    /// 查询对象的字符串字段（多个值用 `,` 连接）。
    pub fn prop_string(&self, name: &str) -> Option<String> {
        self.optional(name)
    }

    /// 查询对象的 `Integer` 字段。
    pub fn prop_i32(&self, name: &str) -> Result<Option<i32>> {
        match self.all(name).first() {
            None => Ok(None),
            Some(raw) => parse_integer::<i32>(raw)
                .map_err(|value| type_mismatch(name, "java.lang.Integer", &value)),
        }
    }

    /// 查询对象的 `Long` 字段。
    pub fn prop_i64(&self, name: &str) -> Result<Option<i64>> {
        match self.all(name).first() {
            None => Ok(None),
            Some(raw) => parse_integer::<i64>(raw)
                .map_err(|value| type_mismatch(name, "java.lang.Long", &value)),
        }
    }

    /// 查询对象的 `Boolean` 字段（Spring `StringToBooleanConverter`：true/on/yes/1 与 false/off/no/0）。
    pub fn prop_bool(&self, name: &str) -> Result<Option<bool>> {
        let Some(raw) = self
            .all(name)
            .first()
            .map(|value| value.trim().to_ascii_lowercase())
        else {
            return Ok(None);
        };
        match raw.as_str() {
            "" => Ok(None),
            "true" | "on" | "yes" | "1" => Ok(Some(true)),
            "false" | "off" | "no" | "0" => Ok(Some(false)),
            _ => Err(type_mismatch(name, "java.lang.Boolean", &raw)),
        }
    }

    /// 查询对象的 `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：
    /// 支持 `name[0]`/`name[1]`、重复的 `name`、以及单个值里用 `,` 分隔；解析失败时回退 ISO 格式。
    pub fn prop_datetime_range(&self, name: &str) -> Result<[Option<NaiveDateTime>; 2]> {
        let indexed: Vec<(usize, &str)> = (0..2)
            .filter_map(|index| {
                self.all(&format!("{name}[{index}]"))
                    .first()
                    .map(|value| (index, *value))
            })
            .collect();
        let mut values: [Option<&str>; 2] = [None, None];
        if indexed.is_empty() {
            let all = self.all(name);
            let parts: Vec<&str> = if all.len() == 1 {
                all[0].split(',').collect()
            } else {
                all
            };
            for (index, part) in parts.into_iter().take(2).enumerate() {
                values[index] = Some(part);
            }
        } else {
            for (index, value) in indexed {
                values[index] = Some(value);
            }
        }
        let mut result = [None, None];
        for (index, value) in values.into_iter().enumerate() {
            let Some(value) = value.map(str::trim).filter(|value| !value.is_empty()) else {
                continue;
            };
            result[index] = Some(parse_date_time(value).ok_or_else(|| {
                Error::invalid_param(&format!(
                    "Failed to convert property value of type 'java.lang.String[]' to required type 'java.time.LocalDateTime[]' for property '{name}'; Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] for value [{value}]"
                ))
            })?);
        }
        Ok(result)
    }

    /// 查询对象的 `Short` 字段。
    pub fn prop_i16(&self, name: &str) -> Result<Option<i16>> {
        match self.all(name).first() {
            None => Ok(None),
            Some(raw) => parse_integer::<i16>(raw)
                .map_err(|value| type_mismatch(name, "java.lang.Short", &value)),
        }
    }

    /// 查询对象的 `Double` 字段（Spring `NumberUtils.parseNumber`：去掉全部空白后 `Double.valueOf`；
    /// 这里只认十进制写法，`Infinity`、`NaN`、十六进制与 `d`/`f` 后缀不支持）。
    pub fn prop_f64(&self, name: &str) -> Result<Option<f64>> {
        let Some(raw) = self.all(name).first().copied() else {
            return Ok(None);
        };
        let trimmed: String = raw.chars().filter(|c| !c.is_whitespace()).collect();
        if trimmed.is_empty() {
            return Ok(None);
        }
        let decimal = trimmed
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'+' | b'-' | b'.' | b'e' | b'E'));
        match trimmed.parse::<f64>() {
            Ok(value) if decimal => Ok(Some(value)),
            _ => Err(type_mismatch(name, "java.lang.Double", &trimmed)),
        }
    }

    /// 查询对象没有 `@DateTimeFormat` 的 `LocalDateTime` 字段：取第一个值，空白为 null，按 ISO
    /// （`yyyy-MM-ddTHH:mm[:ss[.f]]`）解析。Java 先按本地化的 SHORT 格式解析、失败再回退 ISO，这里只认 ISO。
    pub fn prop_datetime(&self, name: &str) -> Result<Option<NaiveDateTime>> {
        let all = self.all(name);
        let Some(raw) = all.first().copied() else {
            return Ok(None);
        };
        if raw.trim().is_empty() {
            return Ok(None);
        }
        NaiveDateTime::parse_from_str(raw, "%Y-%m-%dT%H:%M:%S%.f")
            .or_else(|_| NaiveDateTime::parse_from_str(raw, "%Y-%m-%dT%H:%M"))
            .map(Some)
            .map_err(|_| {
                Error::invalid_param(&format!(
                    "Failed to convert property value of type '{}' to required type 'java.time.LocalDateTime' for property '{name}'; Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [{raw}]",
                    source_type(all.len())
                ))
            })
    }

    /// 查询对象没有 `@DateTimeFormat` 的 `LocalDate` 字段：取第一个值，去首尾空白后为空得 null，按
    /// `ISO_LOCAL_DATE` 解析（不去空白）。对照 Java 探针（`tests/fixtures/web/local-date-java-probe` 同源的
    /// `date-query-java-probe.tsv` EQ 行）；Java 另外接受本地化的 SHORT 格式（如 en_US 的 `1/2/00`），这里不接受。
    pub fn prop_date(&self, name: &str) -> Result<Option<NaiveDate>> {
        let all = self.all(name);
        let Some(raw) = all.first().copied() else {
            return Ok(None);
        };
        if raw.trim().is_empty() {
            return Ok(None);
        }
        match jackson::parse_iso_local_date(raw) {
            Ok(Some(date)) => Ok(Some(date)),
            _ => Err(Error::invalid_param(&format!(
                "Failed to convert property value of type '{}' to required type 'java.time.LocalDate' for property '{name}'; Failed to convert from type [java.lang.String] to type [java.time.LocalDate] for value [{raw}]",
                source_type(all.len())
            ))),
        }
    }

    /// 查询对象的 `LocalDate[]` 字段（代码生成的 BETWEEN，`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：
    /// 先按该格式解析后取日期，失败再按 `ISO_LOCAL_DATE`（Spring `TemporalAccessorParser` 的回退）。取值方式同
    /// [`Self::prop_datetime_range`]；错误文案按 Java 探针（`tests/fixtures/web/local-date-java-probe.tsv` 的 QUERY 行）：
    /// `name[i]` 写法报单个元素，其余报整个数组。
    pub fn prop_date_range(&self, name: &str) -> Result<[Option<NaiveDate>; 2]> {
        let parse = |value: &str| {
            NaiveDateTime::parse_from_str(value, "%Y-%m-%d %H:%M:%S")
                .ok()
                .filter(|_| value.len() == 19)
                .map(|time| time.date())
                .or_else(|| jackson::parse_iso_local_date(value).ok().flatten())
        };
        let mut result = [None, None];
        let indexed: Vec<(usize, &str)> = (0..2)
            .filter_map(|index| {
                self.all(&format!("{name}[{index}]"))
                    .first()
                    .map(|value| (index, *value))
            })
            .collect();
        if !indexed.is_empty() {
            for (index, value) in indexed {
                if value.trim().is_empty() {
                    continue;
                }
                result[index] = Some(parse(value).ok_or_else(|| {
                    Error::invalid_param(&format!(
                        "Failed to convert property value of type 'java.lang.String' to required type 'java.time.LocalDate' for property '{name}[{index}]'; Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat java.time.LocalDate] for value [{value}]"
                    ))
                })?);
            }
            return Ok(result);
        }
        let all = self.all(name);
        let parts: Vec<&str> = if all.len() == 1 {
            all[0].split(',').collect()
        } else {
            all.clone()
        };
        for (index, part) in parts.into_iter().take(2).enumerate() {
            if part.trim().is_empty() {
                continue;
            }
            result[index] = Some(parse(part).ok_or_else(|| {
                Error::invalid_param(&format!(
                    "Failed to convert property value of type '{}' to required type 'java.time.LocalDate[]' for property '{name}'; Failed to convert from type [java.lang.String] to type [java.time.LocalDate] for value [{part}]",
                    source_type(all.len())
                ))
            })?);
        }
        Ok(result)
    }

    /// 绑定 `PageParam`：缺省 1/10；传了空串按 `null` 触发 `@NotNull`。
    pub fn page_param(&self) -> Result<PageParam> {
        let page_no = self.page_field("pageNo", 1, "页码不能为空", "页码最小值为 1", None)?;
        let page_size = self.page_field(
            "pageSize",
            10,
            "每页条数不能为空",
            "每页条数最小值为 1",
            Some((200, "每页条数最大值为 200")),
        )?;
        Ok(PageParam {
            page_no: page_no as u64,
            page_size: page_size as u64,
        })
    }

    fn page_field(
        &self,
        name: &str,
        default: i32,
        not_null: &str,
        min: &str,
        max: Option<(i32, &str)>,
    ) -> Result<i32> {
        if self.all(name).is_empty() {
            return Ok(default);
        }
        let value = self
            .prop_i32(name)?
            .ok_or_else(|| Error::invalid_param(not_null))?;
        if value < 1 {
            return Err(Error::invalid_param(min));
        }
        if let Some((limit, message)) = max
            && value > limit
        {
            return Err(Error::invalid_param(message));
        }
        Ok(value)
    }
}

/// `yyyy-MM-dd HH:mm:ss`（严格），失败时回退 ISO `LocalDateTime.parse`。
pub fn parse_date_time(value: &str) -> Option<NaiveDateTime> {
    NaiveDateTime::parse_from_str(value, "%Y-%m-%d %H:%M:%S")
        .ok()
        .filter(|_| value.len() == 19)
        .or_else(|| NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%S%.f").ok())
        .or_else(|| NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M").ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(error: Error) -> String {
        match error {
            Error::Service { msg, .. } => msg.into_owned(),
            Error::Internal(source) => source.to_string(),
        }
    }

    #[test]
    fn page_param_rules() {
        let page = |query: &str| {
            RequestParams::from_query(query)
                .page_param()
                .map_err(message)
        };
        assert_eq!(page(""), Ok(PageParam::default()));
        assert_eq!(
            page("pageNo=2&pageSize=20"),
            Ok(PageParam {
                page_no: 2,
                page_size: 20
            })
        );
        assert_eq!(
            page("pageNo="),
            Err("请求参数不正确:页码不能为空".to_owned())
        );
        assert_eq!(
            page("pageNo=0"),
            Err("请求参数不正确:页码最小值为 1".to_owned())
        );
        assert_eq!(
            page("pageSize=201"),
            Err("请求参数不正确:每页条数最大值为 200".to_owned())
        );
        assert_eq!(
            page("pageSize=-1"),
            Err("请求参数不正确:每页条数最小值为 1".to_owned())
        );
        assert_eq!(
            page("pageNo=a"),
            Err("请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Integer' for property 'pageNo'; For input string: \"a\"".to_owned())
        );
    }

    #[test]
    fn datetime_range_forms() {
        let range = |query: &str| {
            RequestParams::from_query(query)
                .prop_datetime_range("createTime")
                .map_err(message)
        };
        let a = NaiveDateTime::parse_from_str("2024-01-01 00:00:00", "%Y-%m-%d %H:%M:%S").unwrap();
        let b = NaiveDateTime::parse_from_str("2024-01-31 23:59:59", "%Y-%m-%d %H:%M:%S").unwrap();
        assert_eq!(
            range("createTime%5B0%5D=2024-01-01+00:00:00&createTime%5B1%5D=2024-01-31+23:59:59"),
            Ok([Some(a), Some(b)])
        );
        assert_eq!(
            range("createTime=2024-01-01+00:00:00&createTime=2024-01-31+23:59:59"),
            Ok([Some(a), Some(b)])
        );
        assert_eq!(range("createTime=2024-01-01T00:00:00"), Ok([Some(a), None]));
        assert_eq!(range(""), Ok([None, None]));
        assert!(range("createTime=2024-02-30+00:00:00").is_err());
    }

    fn query_of(spec: &str) -> String {
        let parts: Vec<&str> = spec.split('&').collect();
        let mut serializer = form_urlencoded::Serializer::new(String::new());
        for pair in parts.chunks(2) {
            serializer.append_pair(pair[0], pair.get(1).copied().unwrap_or_default());
        }
        serializer.finish()
    }

    /// `LocalDate[]`（代码生成的 BETWEEN）逐行对照 Java 探针的 QUERY 行。
    #[test]
    fn date_range_matches_java_probe() {
        let probe = include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/web/local-date-java-probe.tsv"
        ));
        let mut checked = 0;
        for line in probe.lines().filter(|line| line.starts_with("QUERY\t")) {
            let fields: Vec<&str> = line.splitn(4, '\t').collect();
            let (spec, outcome, detail) = (fields[1], fields[2], fields[3].trim_end());
            let result = RequestParams::from_query(&query_of(spec))
                .prop_date_range("birthDate")
                .map_err(message);
            match (outcome, result) {
                ("OK", Ok(range)) => {
                    let dates: Vec<String> =
                        range.iter().flatten().map(ToString::to_string).collect();
                    assert_eq!(format!("[{}]", dates.join(", ")), detail, "{spec}");
                }
                ("ERR", Err(msg)) => assert_eq!(msg, format!("请求参数不正确:{detail}"), "{spec}"),
                (outcome, result) => panic!("{spec}：期望 {outcome} {detail}，实际 {result:?}"),
            }
            checked += 1;
        }
        assert_eq!(checked, 12);
    }

    /// 没有 `@DateTimeFormat` 的 `LocalDate`（等值条件），取 Java 探针 `date-query-java-probe.tsv` 的 EQ 行。
    /// en_US 的 SHORT 格式（`1/2/00`）Java 接受、Rust 拒绝，不在这里。
    #[test]
    fn date_equals_matches_java_probe() {
        let rejected = |value: &str, source: &str| {
            Err(format!(
                "请求参数不正确:Failed to convert property value of type '{source}' to required type 'java.time.LocalDate' for property 'birthDate'; Failed to convert from type [java.lang.String] to type [java.time.LocalDate] for value [{value}]"
            ))
        };
        let date = |query: &str| {
            RequestParams::from_query(query)
                .prop_date("birthDate")
                .map(|value| value.map(|date| date.to_string()))
                .map_err(message)
        };
        let ok = |value: &str| Ok(Some(value.to_owned()));
        assert_eq!(date("birthDate=2000-01-02"), ok("2000-01-02"));
        assert_eq!(date("birthDate=2000-02-29"), ok("2000-02-29"));
        assert_eq!(date("birthDate=-0001-01-01"), ok("-0001-01-01"));
        assert_eq!(date("birthDate=0000-01-01"), ok("0000-01-01"));
        assert_eq!(date("birthDate=%2B12000-01-02"), ok("+12000-01-02"));
        assert_eq!(date("birthDate="), Ok(None));
        assert_eq!(date("birthDate=%20%20"), Ok(None));
        assert_eq!(date("birthDate=2000-01-02&birthDate=bad"), ok("2000-01-02"));
        for value in [
            "2000-01-02 00:00:00",
            "2000-01-02T00:00:00",
            " 2000-01-02",
            "2000-01-02 ",
            "2000-1-2",
            "2000/01/02",
            "2000-02-30",
            "2001-02-29",
            "2000-01-02Z",
            "20000102",
            "2000-01-02,2000-01-03",
        ] {
            assert_eq!(
                date(&query_of(&format!("birthDate&{value}"))),
                rejected(value, "java.lang.String"),
                "{value}"
            );
        }
        assert_eq!(
            date("birthDate=bad&birthDate=2000-01-02"),
            rejected("bad", "java.lang.String[]")
        );
    }
}
