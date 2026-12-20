//! 租户作用域，对应 Java `TenantContextHolder` + `TenantDatabaseInterceptor`。
//!
//! 访问带 `tenant_id` 的表时，repo 函数接收 [`TenantCtx`]，查询条件经 [`TenantCtx::condition`] 构造，
//! 插入经 [`TenantCtx::insert_id`] 取租户编号。忽略租户只能显式写 `TenantCtx::Ignore(原因)`。

use sea_orm::sea_query::{Condition, Expr, ExprTrait};
use sea_orm::{ColumnTrait, IntoSimpleExpr};

use crate::common::exception::{Error, Result};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TenantCtx {
    /// 按租户过滤与写入。
    Tenant(i64),
    /// 忽略租户（Java `@TenantIgnore` / `TenantUtils.executeIgnore`），参数写明依据。
    Ignore(&'static str),
}

impl TenantCtx {
    pub fn id(&self) -> Option<i64> {
        match self {
            Self::Tenant(id) => Some(*id),
            Self::Ignore(_) => None,
        }
    }

    /// 查询、更新、删除的租户条件；忽略租户时为恒真条件。
    pub fn condition<C: ColumnTrait>(&self, column: C) -> Condition {
        match self {
            Self::Tenant(id) => Condition::all().add(column.eq(*id)),
            Self::Ignore(_) => Condition::all(),
        }
    }

    /// 联表时按表别名加条件。
    pub fn condition_expr(&self, column: impl IntoSimpleExpr) -> Condition {
        match self {
            Self::Tenant(id) => Condition::all().add(Expr::expr(column.into_simple_expr()).eq(*id)),
            Self::Ignore(_) => Condition::all(),
        }
    }

    /// 插入时写入的租户编号。忽略租户的上下文不能写带租户的表（Java 此时 NPE）。
    pub fn insert_id(&self) -> Result<i64> {
        self.required_id("写入带租户的表")
    }

    /// 必须明确租户的操作（写入、在线推送）取租户编号；忽略租户时报系统异常，不退化为全部租户。
    pub fn required_id(&self, action: &str) -> Result<i64> {
        match self {
            Self::Tenant(id) => Ok(*id),
            Self::Ignore(reason) => Err(Error::internal(format!(
                "忽略租户（{reason}）时不能{action}"
            ))),
        }
    }
}
