//! 部门数据权限，对应 Java `DeptDataPermissionRule`、`DeptDataPermissionRespDTO` 与
//! `@DataPermission(enable = false)`。
//!
//! 只作用于 `system_users`（`dept_id`、`id`）和 `system_dept`（`id`），由这两个 repo 显式拼条件，
//! 不做通用的 SQL 改写。条件形态与 Java 一致：
//! - `all` 为真：不加条件；
//! - 部门条件 `dept_col IN (...)` 与本人条件 `user_col = 登录用户` 取并集；
//! - 两者都没有时恒为假（Java 生成 `null = null`）。
//!
//! 历史角色的 `data_scope_dept_ids` 可能含 `null`（JacksonTypeHandler 原样写出 `[null]`）：Java
//! `buildDeptExpression` 用 `LongValue::new` 拆箱时 NPE，凡经过本规则的查询都按系统异常失败；这里记在
//! [`DeptDataPermission::null_dept`]，拼条件时同样报系统异常。

use std::collections::BTreeSet;

use sea_orm::sea_query::{Expr, ExprTrait};
use sea_orm::{ColumnTrait, Condition};

use crate::common::exception::{Error, Result};

/// Java `DeptDataPermissionRespDTO`。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DeptDataPermission {
    /// 可查看全部数据。
    pub all: bool,
    /// 可查看自己的数据。
    pub self_: bool,
    /// 可查看的部门编号。
    pub dept_ids: BTreeSet<i64>,
    /// 部门编号里有 `null`（来自角色的自定义部门范围）。
    pub null_dept: bool,
}

/// repo 的数据范围参数。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DataScope {
    /// 按登录管理员的部门数据权限过滤。
    Dept {
        user_id: i64,
        permission: DeptDataPermission,
    },
    /// 不过滤，写明原因：对应 Java `@DataPermission(enable = false)`、`DataPermissionUtils.executeIgnore`，
    /// 或 Java 规则本身不生效的情形（非管理员、跨租户访问）。
    Ignore(&'static str),
}

impl DataScope {
    /// 部门条件与本人条件。`dept_col`/`user_col` 为 `None` 表示该表没有对应列。
    fn condition_of(&self, dept: Option<Expr>, user: Option<Expr>) -> Result<Condition> {
        let Self::Dept { permission, .. } = self else {
            return Ok(Condition::all());
        };
        if permission.all {
            return Ok(Condition::all());
        }
        let has_dept = !permission.dept_ids.is_empty() || permission.null_dept;
        if !has_dept && !permission.self_ {
            return Ok(Condition::all().add(never()));
        }
        // 两张表都有部门列：部门集合非空时 Java 先拼部门条件，null 成员在这里拆箱失败
        if permission.null_dept && dept.is_some() {
            return Err(Error::internal(
                "数据权限的部门编号含 null（Java DeptDataPermissionRule 拆箱 NullPointerException）",
            ));
        }
        let dept = dept.filter(|_| has_dept);
        let user = user.filter(|_| permission.self_);
        Ok(match (dept, user) {
            (None, None) => {
                tracing::warn!(?permission, "数据权限没有可用条件，按无权查看处理");
                Condition::all().add(never())
            }
            (Some(dept), None) => Condition::all().add(dept),
            (None, Some(user)) => Condition::all().add(user),
            (Some(dept), Some(user)) => Condition::any().add(dept).add(user),
        })
    }

    /// `system_users` 的条件：`dept_id IN (...) OR id = 登录用户`。
    pub fn users_condition<D: ColumnTrait, U: ColumnTrait>(
        &self,
        dept_col: D,
        id_col: U,
    ) -> Result<Condition> {
        let (dept, user) = self.exprs();
        self.condition_of(
            dept.map(|ids| dept_col.is_in(ids)),
            user.map(|id| id_col.eq(id)),
        )
    }

    /// `system_dept` 的条件：`id IN (...)`；没有本人列，只有「仅本人」权限时看不到任何部门。
    pub fn dept_condition<D: ColumnTrait>(&self, id_col: D) -> Result<Condition> {
        let (dept, _) = self.exprs();
        self.condition_of(dept.map(|ids| id_col.is_in(ids)), None)
    }

    fn exprs(&self) -> (Option<Vec<i64>>, Option<i64>) {
        match self {
            Self::Dept {
                user_id,
                permission,
            } => (
                Some(permission.dept_ids.iter().copied().collect()),
                Some(*user_id),
            ),
            Self::Ignore(_) => (None, None),
        }
    }

    /// Java `DeptServiceImpl#validateDeptListDataScope` 的判定：部门是否在可操作范围内。
    /// 请求参数里的 `null` 成员在受限范围内一律不在范围（`CollUtil.contains(deptIds, null)` 为假）。
    pub fn allows_dept(&self, dept_id: Option<i64>) -> bool {
        match self {
            Self::Dept { permission, .. } => {
                permission.all || dept_id.is_some_and(|id| permission.dept_ids.contains(&id))
            }
            Self::Ignore(_) => true,
        }
    }
}

/// 恒假条件，对应 Java 的 `null = null`。
fn never() -> Expr {
    Expr::val(1).eq(0)
}

#[cfg(test)]
mod tests {
    use sea_orm::entity::prelude::*;
    use sea_orm::{DbBackend, QueryFilter, QueryTrait};

    use super::*;

    #[derive(Clone, Debug, PartialEq, Eq, DeriveEntityModel)]
    #[sea_orm(table_name = "system_users")]
    pub struct Model {
        #[sea_orm(primary_key)]
        pub id: i64,
        pub dept_id: Option<i64>,
    }

    #[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
    pub enum Relation {}

    impl ActiveModelBehavior for ActiveModel {}

    fn sql(scope: &DataScope, users: bool) -> String {
        let condition = if users {
            scope.users_condition(Column::DeptId, Column::Id)
        } else {
            scope.dept_condition(Column::Id)
        }
        .unwrap();
        let sql = Entity::find()
            .filter(condition)
            .build(DbBackend::MySql)
            .to_string();
        // 空条件在 sea-query 里渲染为 `WHERE TRUE`，与无条件等价
        let condition = sql.split(" WHERE ").nth(1).unwrap_or("");
        if condition == "TRUE" { "" } else { condition }.to_owned()
    }

    fn scope(all: bool, self_: bool, ids: &[i64]) -> DataScope {
        DataScope::Dept {
            user_id: 7,
            permission: DeptDataPermission {
                all,
                self_,
                dept_ids: ids.iter().copied().collect(),
                null_dept: false,
            },
        }
    }

    #[test]
    fn five_shapes() {
        assert_eq!(sql(&scope(true, false, &[]), true), "");
        assert_eq!(sql(&DataScope::Ignore("测试"), true), "");
        assert_eq!(sql(&scope(false, false, &[]), true), "1 = 0");
        assert_eq!(
            sql(&scope(false, false, &[100, 101]), true),
            "`system_users`.`dept_id` IN (100, 101)"
        );
        assert_eq!(
            sql(&scope(false, true, &[]), true),
            "`system_users`.`id` = 7"
        );
        assert_eq!(
            sql(&scope(false, true, &[100]), true),
            "`system_users`.`dept_id` IN (100) OR `system_users`.`id` = 7"
        );
        // system_dept 没有本人列：仅本人时看不到部门
        assert_eq!(sql(&scope(false, true, &[]), false), "1 = 0");
        assert_eq!(
            sql(&scope(false, true, &[100]), false),
            "`system_users`.`id` IN (100)"
        );
    }

    /// 部门编号含 null：两张表的条件都报系统异常；可查看全部、不过滤时不受影响。
    #[test]
    fn null_dept_fails_like_java() {
        let with_null = |all: bool, self_: bool, ids: &[i64]| {
            let DataScope::Dept {
                user_id,
                mut permission,
            } = scope(all, self_, ids)
            else {
                unreachable!()
            };
            permission.null_dept = true;
            DataScope::Dept {
                user_id,
                permission,
            }
        };
        for scope in [with_null(false, false, &[]), with_null(false, true, &[100])] {
            assert!(scope.users_condition(Column::DeptId, Column::Id).is_err());
            assert!(scope.dept_condition(Column::Id).is_err());
        }
        assert_eq!(sql(&with_null(true, false, &[]), true), "");
        assert_eq!(sql(&DataScope::Ignore("测试"), false), "");
    }

    #[test]
    fn allows_dept() {
        assert!(scope(true, false, &[]).allows_dept(Some(1)));
        assert!(scope(true, false, &[]).allows_dept(None));
        assert!(scope(false, false, &[1]).allows_dept(Some(1)));
        assert!(!scope(false, true, &[1]).allows_dept(Some(2)));
        assert!(!scope(false, false, &[1]).allows_dept(None));
        assert!(DataScope::Ignore("test").allows_dept(None));
    }
}
