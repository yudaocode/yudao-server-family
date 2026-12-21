//! Java `TenantPackageServiceImpl`。

use sea_orm::sea_query::LockType;
use sea_orm::{ActiveValue::Set, ConnectionTrait, IsolationLevel, TransactionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::security::Caller;
use yudao_framework::{Error, Result};

use super::dto::TenantPackageSaveReqVo;
use super::repo;
use crate::Ctx;
use crate::entity::tenant_package::{self, Column};
use crate::enums::error_code::{
    TENANT_PACKAGE_DISABLE, TENANT_PACKAGE_NAME_DUPLICATE, TENANT_PACKAGE_NOT_EXISTS,
    TENANT_PACKAGE_USED,
};
use crate::support::java_long_set;
use crate::tenant::service as tenant_service;

/// Java `validTenantPackage`：存在且启用。
pub(crate) async fn valid_tenant_package<C: ConnectionTrait>(
    db: &C,
    id: i64,
    previous_id: Option<i64>,
) -> Result<tenant_package::Model> {
    let mut ids = vec![id];
    if let Some(previous) = previous_id.filter(|old| *old != id) {
        ids.push(previous);
    }
    let package = repo::lock_by_ids(db, &ids, LockType::Share)
        .await?
        .into_iter()
        .find(|row| row.id == id)
        .ok_or_else(|| Error::service(TENANT_PACKAGE_NOT_EXISTS))?;
    if package.status == common_status::DISABLE {
        return Err(Error::service_args(
            TENANT_PACKAGE_DISABLE,
            &[&package.name],
        ));
    }
    Ok(package)
}

async fn validate_name_unique<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    name: &str,
) -> Result<()> {
    if name.trim().is_empty() {
        return Ok(());
    }
    match repo::select_by_name(db, name).await? {
        Some(package) if Some(package.id) != id => {
            Err(Error::service(TENANT_PACKAGE_NAME_DUPLICATE))
        }
        _ => Ok(()),
    }
}

pub(crate) struct TenantPackageService<'a> {
    ctx: &'a Ctx,
    caller: &'a Caller,
}

impl<'a> TenantPackageService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, caller: &'a Caller) -> Self {
        Self { ctx, caller }
    }

    pub(super) async fn create_tenant_package(&self, req: TenantPackageSaveReqVo) -> Result<i64> {
        let name = req.name.unwrap_or_default();
        validate_name_unique(&self.ctx.db, None, &name).await?;
        let model = tenant_package::ActiveModel {
            id: yudao_framework::db::request_id(self.ctx.db.get_database_backend(), req.id),
            name: Set(name),
            status: Set(req.status.unwrap_or_default() as i16),
            remark: Set(req.remark),
            menu_ids: Set(req.menu_ids.unwrap_or_default().to_column()),
            ..Default::default()
        };
        Ok(repo::insert(&self.ctx.db, model, self.caller.operator())
            .await?
            .id)
    }

    /// Java `updateTenantPackage`（`@DSTransactional`）：菜单变化时同步使用该套餐的租户的角色菜单。
    pub(super) async fn update_tenant_package(&self, req: TenantPackageSaveReqVo) -> Result<()> {
        let id = req.id.unwrap_or_default();
        // 等待套餐排他锁后，普通查询也要读到刚提交的租户和授权。
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let old = repo::lock_by_ids(&txn, &[id], LockType::Update)
            .await?
            .into_iter()
            .next()
            .ok_or_else(|| Error::service(TENANT_PACKAGE_NOT_EXISTS))?;
        let name = req.name.unwrap_or_default();
        validate_name_unique(&txn, Some(id), &name).await?;
        let new_menu_ids = req.menu_ids.unwrap_or_default();
        let mut columns: Vec<(Column, sea_orm::Value)> = vec![
            (Column::Name, name.into()),
            (Column::MenuIds, new_menu_ids.to_column().into()),
        ];
        if let Some(status) = req.status {
            columns.push((Column::Status, (status as i16).into()));
        }
        if let Some(remark) = req.remark {
            columns.push((Column::Remark, remark.into()));
        }
        repo::update_by_id(&txn, id, columns, self.caller.operator()).await?;
        // Java `isEqualList` 按两个 HashSet 的遍历顺序逐个比较（成员相同但同桶先后不同也算变化）
        if menu_ids(&old).members() != new_menu_ids.members() {
            for tenant in tenant_service::get_tenant_list_by_package_id(&txn, id).await? {
                tenant_service::update_tenant_role_menu(
                    &txn,
                    tenant.id,
                    &new_menu_ids,
                    self.caller.operator(),
                )
                .await?;
            }
        }
        txn.commit().await?;
        Ok(())
    }

    pub(super) async fn delete_tenant_package(&self, id: i64) -> Result<()> {
        self.delete_packages(&[id], true).await
    }

    /// Java `deleteTenantPackageList`：只检查是否被使用，不检查存在。
    pub(super) async fn delete_tenant_package_list(&self, ids: &[i64]) -> Result<()> {
        self.delete_packages(ids, false).await
    }

    async fn delete_packages(&self, ids: &[i64], require_exists: bool) -> Result<()> {
        if ids.is_empty() {
            return Ok(());
        }
        // TiDB 默认快照始于事务开始，等锁后按已提交数据重新统计套餐引用。
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let locked = repo::lock_by_ids(&txn, ids, LockType::Update).await?;
        if require_exists && locked.is_empty() {
            return Err(Error::service(TENANT_PACKAGE_NOT_EXISTS));
        }
        for &id in ids {
            if tenant_service::get_tenant_count_by_package_id(&txn, id).await? > 0 {
                return Err(Error::service(TENANT_PACKAGE_USED));
            }
        }
        repo::delete_by_ids(&txn, ids, self.caller.operator()).await?;
        txn.commit().await?;
        Ok(())
    }

    pub(super) async fn get_tenant_package(
        &self,
        id: i64,
    ) -> Result<Option<tenant_package::Model>> {
        repo::select_by_id(&self.ctx.db, id).await
    }

    pub(super) async fn get_tenant_package_page(
        &self,
        page: PageParam,
        name: Option<&str>,
        status: Option<i32>,
        remark: Option<&str>,
        create_time: [Option<chrono::NaiveDateTime>; 2],
    ) -> Result<PageResult<tenant_package::Model>> {
        repo::select_page(&self.ctx.db, page, name, status, remark, create_time).await
    }

    pub(super) async fn get_enable_list(&self) -> Result<Vec<tenant_package::Model>> {
        repo::select_list_by_status(&self.ctx.db, common_status::ENABLE).await
    }
}

/// 套餐的菜单编号集合（Java `Set<Long>`，历史数据可含 `null`）。
pub(crate) fn menu_ids(package: &tenant_package::Model) -> LongSet {
    java_long_set(Some(&package.menu_ids))
}
