//! 分页与查询对象的参数绑定，对应 Java `PageParam`、`PageResult`、`SortablePageParam`
//! 与 Spring 把查询参数绑定到 VO（`ModelAttributeMethodProcessor`）的规则。
//!
//! 查询对象的字段由各 handler 用 [`RequestParams`] 的 `prop_*` 方法逐个读取：
//! 非字符串字段的空串按 `null` 处理；类型不匹配时返回
//! `请求参数不正确:Failed to convert property value of type 'java.lang.String' to required type '…' for property '…'; For input string: "…"`。

use chrono::NaiveDateTime;
use sea_orm::{ConnectionTrait, EntityTrait, FromQueryResult, PaginatorTrait, QuerySelect, Select};
use serde::Serialize;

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
}
