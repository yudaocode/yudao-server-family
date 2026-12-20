//! 模块内共用的小工具：带数据范围的调用方、JSON 编号集合列的读写。

use std::collections::BTreeSet;

use yudao_framework::Result;
use yudao_framework::common::enums::user_type;
use yudao_framework::datapermission::DataScope;
use yudao_framework::security::Caller;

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

/// 按出现顺序读取（用于需要保持 Java 迭代顺序的场景）。
pub(crate) fn parse_long_list(text: Option<&str>) -> Vec<i64> {
    let Some(text) = text.map(str::trim).filter(|text| !text.is_empty()) else {
        return Vec::new();
    };
    serde_json::from_str::<Option<Vec<i64>>>(text)
        .ok()
        .flatten()
        .unwrap_or_default()
}

/// 写 JacksonTypeHandler 格式：紧凑 JSON 数组 `[1,2]`。
pub(crate) fn to_json_ids<'a>(ids: impl IntoIterator<Item = &'a i64>) -> String {
    let ids: Vec<i64> = ids.into_iter().copied().collect();
    serde_json::to_string(&ids).unwrap_or_else(|_| "[]".to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_ids() {
        assert_eq!(parse_long_set(Some("[1, 2,2]")), BTreeSet::from([1, 2]));
        assert!(parse_long_set(Some("")).is_empty());
        assert!(parse_long_set(None).is_empty());
        assert_eq!(parse_long_list(Some("[3,1]")), vec![3, 1]);
        assert_eq!(to_json_ids(&[1, 2]), "[1,2]");
    }
}
