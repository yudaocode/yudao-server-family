//! Java `DeptServiceImpl`。没有事务和操作日志（与 Java 一致）。
//!
//! 与 Java 的差异：`getChildDeptIdListFromCache` 的 `dept_children_ids` 缓存不实现，每次查库，
//! 部门变更提交后立即生效（见 rust/DIFF.md）。

use std::collections::{BTreeSet, HashMap};

use sea_orm::{ActiveValue::Set, ConnectionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::datapermission::DataScope;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::DeptSaveReqVo;
use super::repo;
use crate::entity::dept::{self, Column};
use crate::enums::error_code::{
    DEPT_EXITS_CHILDREN, DEPT_NAME_DUPLICATE, DEPT_NOT_ENABLE, DEPT_NOT_FOUND, DEPT_NOT_IN_SCOPE,
    DEPT_PARENT_ERROR, DEPT_PARENT_IS_CHILD, DEPT_PARENT_NOT_EXITS,
};

const PARENT_ID_ROOT: i64 = 0;
/// Java 用 `Short.MAX_VALUE` 限制遍历层数，防止脏数据成环。
const MAX_DEPTH: usize = i16::MAX as usize;

pub(crate) async fn create_dept<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    operator: Option<String>,
    req: DeptSaveReqVo,
) -> Result<i64> {
    let parent_id = req.parent_id.unwrap_or(PARENT_ID_ROOT);
    validate_parent_dept(db, tenant, scope, None, parent_id).await?;
    let name = req.name.clone().unwrap_or_default();
    validate_dept_name_unique(db, tenant, scope, None, parent_id, &name).await?;
    let model = dept::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(name),
        parent_id: Set(parent_id),
        sort: Set(req.sort.unwrap_or_default()),
        leader_user_id: Set(req.leader_user_id),
        phone: Set(req.phone),
        email: Set(req.email),
        status: Set(req.status.unwrap_or_default() as i16),
        ..Default::default()
    };
    Ok(repo::insert(db, tenant, model, operator).await?.id)
}

pub(crate) async fn update_dept<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    operator: Option<String>,
    req: DeptSaveReqVo,
) -> Result<()> {
    let parent_id = req.parent_id.unwrap_or(PARENT_ID_ROOT);
    // Java 不校验编号必填：为空时跳过存在校验，父部门、名称按新增校验，`updateById` 不命中任何行，照常成功
    if let Some(id) = req.id {
        validate_dept_exists(db, tenant, scope, id).await?;
    }
    validate_parent_dept(db, tenant, scope, req.id, parent_id).await?;
    let name = req.name.clone().unwrap_or_default();
    validate_dept_name_unique(db, tenant, scope, req.id, parent_id, &name).await?;
    let Some(id) = req.id else {
        return Ok(());
    };
    // updateById：null 字段不更新
    let mut columns = vec![
        (Column::Name, name.into()),
        (Column::ParentId, parent_id.into()),
    ];
    if let Some(sort) = req.sort {
        columns.push((Column::Sort, sort.into()));
    }
    if let Some(leader) = req.leader_user_id {
        columns.push((Column::LeaderUserId, leader.into()));
    }
    if let Some(phone) = req.phone {
        columns.push((Column::Phone, phone.into()));
    }
    if let Some(email) = req.email {
        columns.push((Column::Email, email.into()));
    }
    if let Some(status) = req.status {
        columns.push((Column::Status, (status as i16).into()));
    }
    repo::update_by_id(db, tenant, scope, id, columns, operator).await?;
    Ok(())
}

pub(crate) async fn delete_dept<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
    operator: Option<String>,
) -> Result<()> {
    validate_dept_exists(db, tenant, scope, id).await?;
    if repo::count_by_parent_id(db, tenant, scope, id).await? > 0 {
        return Err(Error::service(DEPT_EXITS_CHILDREN));
    }
    repo::delete_by_ids(db, tenant, scope, &[id], operator).await?;
    Ok(())
}

/// Java `deleteDeptList(ids, loginUserId)`：先校验数据范围，再逐个检查子部门；不检查是否存在。
/// `null` 成员：受限范围内报不在范围；否则 `parent_id = null` 与 `IN (null)` 都匹配不到行。
pub(crate) async fn delete_dept_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    ids: &[Option<i64>],
    operator: Option<String>,
) -> Result<()> {
    for id in ids {
        if !scope.allows_dept(*id) {
            let shown = id.map_or_else(|| "null".to_owned(), |id| id.to_string());
            return Err(Error::service_args(DEPT_NOT_IN_SCOPE, &[&shown]));
        }
    }
    let ids = yudao_framework::db::present_ids(ids);
    for id in &ids {
        if repo::count_by_parent_id(db, tenant, scope, *id).await? > 0 {
            return Err(Error::service(DEPT_EXITS_CHILDREN));
        }
    }
    repo::delete_by_ids(db, tenant, scope, &ids, operator).await?;
    Ok(())
}

async fn validate_dept_exists<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
) -> Result<dept::Model> {
    repo::select_by_id(db, tenant, scope, id)
        .await?
        .ok_or_else(|| Error::service(DEPT_NOT_FOUND))
}

/// Java `validateParentDept`：不能是自己；父部门要存在；沿父链向上不能遇到自己。
async fn validate_parent_dept<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: Option<i64>,
    parent_id: i64,
) -> Result<()> {
    if parent_id == PARENT_ID_ROOT {
        return Ok(());
    }
    if id == Some(parent_id) {
        return Err(Error::service(DEPT_PARENT_ERROR));
    }
    let Some(mut parent) = repo::select_by_id(db, tenant, scope, parent_id).await? else {
        return Err(Error::service(DEPT_PARENT_NOT_EXITS));
    };
    let Some(id) = id else {
        return Ok(());
    };
    for _ in 0..MAX_DEPTH {
        let ancestor_id = parent.parent_id;
        if ancestor_id == id {
            return Err(Error::service(DEPT_PARENT_IS_CHILD));
        }
        if ancestor_id == PARENT_ID_ROOT {
            break;
        }
        match repo::select_by_id(db, tenant, scope, ancestor_id).await? {
            Some(next) => parent = next,
            None => break,
        }
    }
    Ok(())
}

/// Java `validateDeptNameUnique`：同一父部门下名称唯一。
async fn validate_dept_name_unique<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: Option<i64>,
    parent_id: i64,
    name: &str,
) -> Result<()> {
    match repo::select_by_parent_id_and_name(db, tenant, scope, parent_id, name).await? {
        Some(dept) if Some(dept.id) != id => Err(Error::service(DEPT_NAME_DUPLICATE)),
        _ => Ok(()),
    }
}

pub(crate) async fn get_dept<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
) -> Result<Option<dept::Model>> {
    repo::select_by_id(db, tenant, scope, id).await
}

/// Java `getDeptList(reqVO)`：取出后按 `sort` 稳定排序。
pub(crate) async fn get_dept_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<Vec<dept::Model>> {
    let mut list = repo::select_list(db, tenant, scope, name, status).await?;
    list.sort_by_key(|dept| dept.sort);
    Ok(list)
}

/// Java `getDeptMap(ids)`。
pub(crate) async fn get_dept_map<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    ids: &[i64],
) -> Result<HashMap<i64, dept::Model>> {
    Ok(repo::select_by_ids(db, tenant, scope, ids)
        .await?
        .into_iter()
        .map(|dept| (dept.id, dept))
        .collect())
}

/// Java `getChildDeptList(ids)`：逐层查询全部后代（不含自身），按发现顺序。
pub(crate) async fn get_child_dept_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
) -> Result<Vec<dept::Model>> {
    let mut result = Vec::new();
    let mut seen = BTreeSet::from([id]);
    let mut parents = vec![id];
    for _ in 0..MAX_DEPTH {
        let children = repo::select_list_by_parent_id(db, tenant, scope, &parents).await?;
        let children: Vec<dept::Model> = children
            .into_iter()
            .filter(|dept| seen.insert(dept.id))
            .collect();
        if children.is_empty() {
            break;
        }
        parents = children.iter().map(|dept| dept.id).collect();
        result.extend(children);
    }
    Ok(result)
}

/// Java `getChildDeptIdListFromCache`：`@DataPermission(enable = false)`，不受数据范围约束。
pub(crate) async fn get_child_dept_ids<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<BTreeSet<i64>> {
    let scope =
        DataScope::Ignore("Java getChildDeptIdListFromCache 标注 @DataPermission(enable = false)");
    Ok(get_child_dept_list(db, tenant, &scope, id)
        .await?
        .into_iter()
        .map(|dept| dept.id)
        .collect())
}

/// Java `validateDeptList(ids)`：部门存在且启用。
pub(crate) async fn validate_dept_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    let map = get_dept_map(db, tenant, scope, ids).await?;
    for id in ids {
        let dept = map.get(id).ok_or_else(|| Error::service(DEPT_NOT_FOUND))?;
        if dept.status != common_status::ENABLE {
            return Err(Error::service_args(DEPT_NOT_ENABLE, &[&dept.name]));
        }
    }
    Ok(())
}
