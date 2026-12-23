//! Java `RoleServiceImpl`。只有 create/update/delete（单个）记操作日志。
//!
//! 与 Java 的差异：`role` 缓存不实现，每次查库（见 rust/DIFF.md）。

use sea_orm::{ActiveValue::Set, ConnectionTrait, TransactionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::PageResult;
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::common::util::str::has_text;
use yudao_framework::operatelog::{Diff, OperateLog};
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::RoleSaveReqVo;
use super::repo::{self, RolePage, RolePageQuery};
use crate::Ctx;
use crate::entity::role::{self, Column};
use crate::enums::error_code::{
    ROLE_ADMIN_CODE_ERROR, ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE, ROLE_CODE_DUPLICATE,
    ROLE_NAME_DUPLICATE, ROLE_NOT_EXISTS,
};
use crate::enums::{data_scope, role_code, role_type};
use crate::logger::operate_log::{self, log_type};
use crate::permission::service as permission;

/// Java `createRole(vo, type)`（在调用方事务内）：类型默认自定义，数据范围默认全部。
pub(crate) async fn create_role_in<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: &RoleSaveReqVo,
    kind: Option<i16>,
) -> Result<(i64, OperateLog)> {
    let name = req.name.clone().unwrap_or_default();
    let code = req.code.clone().unwrap_or_default();
    validate_role_duplicate(db, tenant, &name, &code, None).await?;
    let model = role::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(name.clone()),
        code: Set(code),
        sort: Set(req.sort.unwrap_or_default()),
        status: Set(req
            .status
            .map_or(common_status::ENABLE, |status| status as i16)),
        r#type: Set(kind.unwrap_or(role_type::CUSTOM)),
        remark: Set(req.remark.clone()),
        data_scope: Set(data_scope::ALL),
        ..Default::default()
    };
    let created = repo::insert(db, tenant, model, operator).await?;
    let log = OperateLog {
        log_type: log_type::SYSTEM_ROLE,
        sub_type: "创建角色",
        biz_id: created.id,
        action: format!("创建了角色【{name}】"),
    };
    Ok((created.id, log))
}

/// Java `validateRoleDuplicate`：`super_admin` 不能使用；名称、编码在租户内唯一。
async fn validate_role_duplicate<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    name: &str,
    code: &str,
    id: Option<i64>,
) -> Result<()> {
    if code == role_code::SUPER_ADMIN {
        return Err(Error::service_args(ROLE_ADMIN_CODE_ERROR, &[&code]));
    }
    if let Some(role) = repo::select_one_by(db, tenant, Column::Name, name).await?
        && Some(role.id) != id
    {
        return Err(Error::service_args(ROLE_NAME_DUPLICATE, &[&name]));
    }
    if !has_text(code) {
        return Ok(());
    }
    if let Some(role) = repo::select_one_by(db, tenant, Column::Code, code).await?
        && Some(role.id) != id
    {
        return Err(Error::service_args(ROLE_CODE_DUPLICATE, &[&code]));
    }
    Ok(())
}

/// Java `validateRoleForUpdate`：存在且不是内置角色。
async fn validate_role_for_update<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<role::Model> {
    let role = repo::select_by_id(db, tenant, id)
        .await?
        .ok_or_else(|| Error::service(ROLE_NOT_EXISTS))?;
    if role.r#type == role_type::SYSTEM {
        return Err(Error::service(ROLE_CAN_NOT_UPDATE_SYSTEM_TYPE_ROLE));
    }
    Ok(role)
}

pub(crate) struct RoleService<'a> {
    ctx: &'a Ctx,
    caller: &'a Caller,
}

impl<'a> RoleService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, caller: &'a Caller) -> Self {
        Self { ctx, caller }
    }

    pub(crate) async fn create_role(&self, req: RoleSaveReqVo) -> Result<i64> {
        let txn = self.ctx.db.begin().await?;
        let (id, log) = create_role_in(
            &txn,
            &self.caller.tenant,
            self.caller.operator(),
            &req,
            None,
        )
        .await?;
        txn.commit().await?;
        operate_log::dispatch(&self.ctx.db, self.caller, vec![(self.caller.tenant, log)]).await;
        Ok(id)
    }

    /// Java `updateRole`：没有事务。
    pub(crate) async fn update_role(&self, req: RoleSaveReqVo) -> Result<()> {
        let db = &self.ctx.db;
        let tenant = &self.caller.tenant;
        let id = req.id.unwrap_or_default();
        let old = validate_role_for_update(db, tenant, id).await?;
        let name = req.name.clone().unwrap_or_default();
        let code = req.code.clone().unwrap_or_default();
        validate_role_duplicate(db, tenant, &name, &code, Some(id)).await?;
        let mut columns: Vec<(Column, sea_orm::Value)> =
            vec![(Column::Name, name.into()), (Column::Code, code.into())];
        if let Some(sort) = req.sort {
            columns.push((Column::Sort, sort.into()));
        }
        if let Some(status) = req.status {
            columns.push((Column::Status, (status as i16).into()));
        }
        if let Some(remark) = req.remark.clone() {
            columns.push((Column::Remark, remark.into()));
        }
        repo::update_by_id(db, tenant, id, columns, self.caller.operator()).await?;
        let mut diff = Diff::new();
        diff.scalar("name", "角色名称", Some(old.name.clone()), req.name.clone())
            .scalar("code", "角色标志", Some(old.code.clone()), req.code.clone())
            .scalar(
                "sort",
                "显示顺序",
                Some(old.sort.to_string()),
                req.sort.map(|v| v.to_string()),
            )
            .scalar(
                "status",
                "状态",
                Some(old.status.to_string()),
                req.status.map(|v| v.to_string()),
            )
            .scalar("remark", "备注", old.remark.clone(), req.remark.clone());
        let log = OperateLog {
            log_type: log_type::SYSTEM_ROLE,
            sub_type: "更新角色",
            biz_id: id,
            action: format!("更新了角色【{}】: {}", old.name, diff.finish()),
        };
        operate_log::dispatch(db, self.caller, vec![(*tenant, log)]).await;
        Ok(())
    }

    /// Java `deleteRole`（`@Transactional`）：删除角色及其用户、菜单关联。
    pub(crate) async fn delete_role(&self, id: i64) -> Result<()> {
        let tenant = &self.caller.tenant;
        let txn = self.ctx.db.begin().await?;
        let role = validate_role_for_update(&txn, tenant, id).await?;
        repo::delete_by_ids(&txn, tenant, &[id], self.caller.operator()).await?;
        permission::process_role_deleted(&txn, tenant, id).await?;
        txn.commit().await?;
        let log = OperateLog {
            log_type: log_type::SYSTEM_ROLE,
            sub_type: "删除角色",
            biz_id: id,
            action: format!("删除了角色【{}】", role.name),
        };
        operate_log::dispatch(&self.ctx.db, self.caller, vec![(*tenant, log)]).await;
        Ok(())
    }

    /// Java `deleteRoleList`：没有操作日志。按顺序校验，`null` 成员查不到角色报不存在。
    pub(crate) async fn delete_role_list(&self, ids: &[Option<i64>]) -> Result<()> {
        let tenant = &self.caller.tenant;
        let txn = self.ctx.db.begin().await?;
        for id in ids {
            let id = id.ok_or_else(|| Error::service(ROLE_NOT_EXISTS))?;
            validate_role_for_update(&txn, tenant, id).await?;
        }
        let ids = yudao_framework::db::present_ids(ids);
        repo::delete_by_ids(&txn, tenant, &ids, self.caller.operator()).await?;
        for id in &ids {
            permission::process_role_deleted(&txn, tenant, *id).await?;
        }
        txn.commit().await?;
        Ok(())
    }

    /// Java `updateRoleDataScope`：内置角色也不能改；不校验部门。部门集合按 `HashSet` 顺序写 JSON 列（`null` 成员
    /// 照写）；为 `None`（请求显式 `null`）时 `updateById` 跳过该列。
    pub(crate) async fn update_role_data_scope(
        &self,
        id: i64,
        scope: i16,
        dept_ids: Option<&LongSet>,
    ) -> Result<()> {
        let db = &self.ctx.db;
        validate_role_for_update(db, &self.caller.tenant, id).await?;
        let mut columns = vec![(Column::DataScope, scope.into())];
        if let Some(dept_ids) = dept_ids {
            columns.push((Column::DataScopeDeptIds, dept_ids.to_column().into()));
        }
        repo::update_by_id(db, &self.caller.tenant, id, columns, self.caller.operator()).await?;
        Ok(())
    }

    pub(crate) async fn get_role(&self, id: i64) -> Result<Option<role::Model>> {
        repo::select_by_id(&self.ctx.db, &self.caller.tenant, id).await
    }

    pub(crate) async fn get_role_page(
        &self,
        page: RolePage,
        query: RolePageQuery,
    ) -> Result<PageResult<role::Model>> {
        repo::select_page(&self.ctx.db, &self.caller.tenant, page, query).await
    }

    /// Java `getRoleListByStatus([ENABLE])` 后按 `sort` 升序。
    pub(crate) async fn get_enable_role_list(&self) -> Result<Vec<role::Model>> {
        let mut list = repo::select_list_by_status(
            &self.ctx.db,
            &self.caller.tenant,
            &[common_status::ENABLE],
        )
        .await?;
        list.sort_by_key(|role| role.sort);
        Ok(list)
    }
}
