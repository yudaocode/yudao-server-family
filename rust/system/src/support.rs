//! 模块内共用的小工具：带数据范围的调用方、JSON 编号集合列的读写。

use std::collections::BTreeSet;

use yudao_framework::common::enums::user_type;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::datapermission::DataScope;
use yudao_framework::security::Caller;
use yudao_framework::{Error, Result};

use crate::Ctx;
use crate::permission::service::get_dept_data_permission;

/// 调用方加上部门数据权限，用于读写 `system_users`、`system_dept` 的接口。
pub(crate) struct Actor {
    pub caller: Caller,
    pub scope: DataScope,
}

impl Actor {
    /// 计算数据范围，对应 Java `DeptDataPermissionRule#getExpression` 的前置判断：
    /// 非管理员、跨租户访问（Java `skipPermissionCheck`）不过滤。
    pub(crate) async fn load(ctx: &Ctx, caller: Caller) -> Result<Self> {
        let scope = if caller.user.user_type != user_type::ADMIN {
            DataScope::Ignore("非管理员用户，Java DeptDataPermissionRule 不生效")
        } else if caller.is_visiting() {
            DataScope::Ignore("跨租户访问，Java skipPermissionCheck 跳过数据权限")
        } else {
            DataScope::Dept {
                user_id: caller.user.id,
                permission: get_dept_data_permission(&ctx.db, &caller.tenant, caller.user.id)
                    .await?,
            }
        };
        Ok(Self { caller, scope })
    }
}

/// 读 JacksonTypeHandler 存的 `Set<Long>`/`List<Long>`：`[1,2]`、`[1, 2]`；空串和 `null` 为空集合。
/// 非法内容按空集合处理并记录警告（Java 反序列化失败会抛异常，这里避免整页查询失败）。
pub(crate) fn parse_long_set(text: Option<&str>) -> BTreeSet<i64> {
    let Some(text) = text.map(str::trim).filter(|text| !text.is_empty()) else {
        return BTreeSet::new();
    };
    match serde_json::from_str::<Option<Vec<i64>>>(text) {
        Ok(ids) => ids.unwrap_or_default().into_iter().collect(),
        Err(error) => {
            tracing::warn!(%error, text, "编号集合列不是 JSON 数组");
            BTreeSet::new()
        }
    }
}

/// 读 JacksonTypeHandler 存的 `Set<Long>` 列并按 Java `HashSet` 的遍历顺序输出，`null` 成员原样保留；空串、
/// `null` 为 `None`（Java 字段为 null）。非法内容按空集合处理并记录警告（同 [`parse_long_set`]）。
pub(crate) fn json_long_set(text: Option<&str>) -> Option<Vec<Option<JsonLong>>> {
    match LongSet::parse_column(text) {
        Ok(set) => set.map(|set| set.members().iter().map(|id| id.map(JsonLong)).collect()),
        Err(error) => {
            tracing::warn!(%error, text, "编号集合列不是 JSON 数组");
            Some(Vec::new())
        }
    }
}

/// 读 `Set<Long>` 列为 [`LongSet`]；空串、`null` 与非法内容为空集合（非法时记录警告）。
pub(crate) fn java_long_set(text: Option<&str>) -> LongSet {
    LongSet::parse_column(text)
        .unwrap_or_else(|error| {
            tracing::warn!(%error, text, "编号集合列不是 JSON 数组");
            None
        })
        .unwrap_or_default()
}

/// 写 JacksonTypeHandler 格式：紧凑 JSON 数组 `[1,2]`。
pub(crate) fn to_json_ids<'a>(ids: impl IntoIterator<Item = &'a i64>) -> String {
    let ids: Vec<i64> = ids.into_iter().copied().collect();
    serde_json::to_string(&ids).unwrap_or_else(|_| "[]".to_owned())
}

/// 写入 `tinyint`、`int2` 列的值；超出范围时与 Java 写库失败一样报系统异常。
pub(crate) fn small_int(value: i32) -> Result<i16> {
    i16::try_from(value).map_err(Error::internal)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_ids() {
        assert_eq!(parse_long_set(Some("[1, 2,2]")), BTreeSet::from([1, 2]));
        assert!(parse_long_set(Some("")).is_empty());
        assert!(parse_long_set(None).is_empty());
        assert_eq!(to_json_ids(&[1, 2]), "[1,2]");
    }

    /// `Set<Long>` 列：HashSet 遍历顺序、null 成员保留，空串为 null。
    #[test]
    fn long_set_columns() {
        let shown = |text| {
            json_long_set(Some(text)).map(|ids| {
                ids.into_iter()
                    .map(|id| id.map(|id| id.0))
                    .collect::<Vec<_>>()
            })
        };
        assert_eq!(
            shown("[33,2,17,1]"),
            Some(vec![Some(33), Some(17), Some(1), Some(2)])
        );
        assert_eq!(shown("[139,null]"), Some(vec![None, Some(139)]));
        assert_eq!(shown(""), None);
        assert_eq!(shown("x"), Some(vec![]));
        assert_eq!(java_long_set(Some("[3,1,17]")).to_column(), "[1,17,3]");
        assert!(java_long_set(Some("x")).is_empty());
    }
}
