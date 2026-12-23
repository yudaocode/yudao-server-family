use sea_orm::sea_query::LockType;
use sea_orm::{ActiveValue, ConnectionTrait, IsolationLevel, TransactionTrait};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::datapermission::DataScope;
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::{TenantSaveReqVo, join_websites};
use super::repo::{self, TenantPageQuery};
use crate::Ctx;
use crate::entity::tenant::{self, Column};
use crate::enums::error_code::{
    TENANT_CAN_NOT_UPDATE_SYSTEM, TENANT_DISABLE, TENANT_EXPIRE, TENANT_NAME_DUPLICATE,
    TENANT_NOT_EXISTS, TENANT_WEBSITE_DUPLICATE,
};
use crate::enums::{role_code, role_type};
use crate::logger::operate_log;
use crate::permission::grant::service as grant;
use crate::permission::role;
use crate::support::small_int;
use crate::tenant::package::service as package_service;
use crate::user::UserSaveReqVo;

/// `TenantDO.PACKAGE_ID_SYSTEM`：系统租户的套餐编号。
pub(crate) const PACKAGE_ID_SYSTEM: i64 = 0;

pub(crate) struct TenantService<'a> {
    ctx: &'a Ctx,
}

impl<'a> TenantService<'a> {
    pub(crate) fn new(ctx: &'a Ctx) -> Self {
        Self { ctx }
    }

    /// 在调用方的连接或事务里取当前租户；不存在时 Java `handleTenantInfo` 空指针，这里报系统异常。
    pub(crate) async fn get_tenant_in<C: sea_orm::ConnectionTrait>(
        db: &C,
        id: i64,
    ) -> Result<tenant::Model> {
        repo::select_by_id(db, id)
            .await?
            .ok_or_else(|| Error::internal(format!("租户({id})不存在")))
    }

    pub(crate) async fn get_tenant(&self, id: i64) -> Result<Option<tenant::Model>> {
        repo::select_by_id(&self.ctx.db, id).await
    }

    pub(crate) async fn get_tenant_by_name(&self, name: &str) -> Result<Option<tenant::Model>> {
        repo::select_by_name(&self.ctx.db, name).await
    }

    /// Java `getTenantByWebsite`：取匹配列表的第一个。
    pub(crate) async fn get_tenant_by_website(
        &self,
        website: &str,
    ) -> Result<Option<tenant::Model>> {
        Ok(repo::select_list_by_website(&self.ctx.db, website)
            .await?
            .into_iter()
            .next())
    }

    pub(crate) async fn get_tenant_list_by_status(
        &self,
        status: i16,
    ) -> Result<Vec<tenant::Model>> {
        repo::select_list_by_status(&self.ctx.db, status).await
    }

    /// Java `TenantServiceImpl#validTenant`：不存在、禁用、过期依次报错。
    ///
    /// Java 经 `TenantFrameworkServiceImpl` 有 1 分钟的本地缓存；这里每次查库（见 rust/DIFF.md）。
    pub(crate) async fn valid_tenant(&self, id: i64) -> Result<()> {
        let tenant = self
            .get_tenant(id)
            .await?
            .ok_or_else(|| Error::service(TENANT_NOT_EXISTS))?;
        if tenant.status == common_status::DISABLE {
            return Err(Error::service_args(TENANT_DISABLE, &[&tenant.name]));
        }
        if tenant.expire_time < yudao_framework::common::util::time::now() {
            return Err(Error::service_args(TENANT_EXPIRE, &[&tenant.name]));
        }
        Ok(())
    }
}

pub(crate) async fn get_tenant_list_by_package_id<C: ConnectionTrait>(
    db: &C,
    package_id: i64,
) -> Result<Vec<tenant::Model>> {
    repo::select_list_by_package_id(db, package_id).await
}

pub(crate) async fn get_tenant_count_by_package_id<C: ConnectionTrait>(
    db: &C,
    package_id: i64,
) -> Result<u64> {
    repo::count_by_package_id(db, package_id).await
}

/// Java `handleTenantMenu`：当前租户可用的菜单编号（套餐的 `Set<Long>`，历史数据可含 `null`）；系统租户为
/// `None`（全部菜单）。租户或套餐不存在时 Java 空指针，这里报系统异常，不能当成空菜单。
pub(crate) async fn get_tenant_menu_ids<C: ConnectionTrait>(
    db: &C,
    tenant_id: i64,
    lock: Option<LockType>,
) -> Result<Option<LongSet>> {
    let tenant = repo::select_by_id_with_lock(db, tenant_id, lock)
        .await?
        .ok_or_else(|| Error::internal(format!("租户({tenant_id})不存在")))?;
    if tenant.package_id == PACKAGE_ID_SYSTEM {
        return Ok(None);
    }
    let package = if let Some(lock) = lock {
        crate::tenant::package::repo::lock_by_ids(db, &[tenant.package_id], lock)
            .await?
            .into_iter()
            .next()
    } else {
        crate::tenant::package::repo::select_by_id(db, tenant.package_id).await?
    }
    .ok_or_else(|| Error::internal(format!("租户套餐({})不存在", tenant.package_id)))?;
    Ok(Some(package_service::menu_ids(&package)))
}

/// Java `updateTenantRoleMenu`：租户管理员角色对齐套餐菜单（套餐含 `null` 时插入失败、整体回滚），其它角色只保留
/// 套餐内的菜单（`CollUtil.intersectionDistinct`，结果都已授予，只会删除）。
pub(crate) async fn update_tenant_role_menu<C: ConnectionTrait>(
    db: &C,
    tenant_id: i64,
    menu_ids: &LongSet,
    operator: Option<String>,
) -> Result<()> {
    let tenant = TenantCtx::Tenant(tenant_id);
    for role in role::repo::select_list(db, &tenant).await? {
        if role.tenant_id != tenant_id {
            return Err(Error::internal(format!(
                "角色({}/{}) 租户不匹配",
                role.id, role.tenant_id
            )));
        }
        let wanted = if role.code == role_code::TENANT_ADMIN {
            menu_ids.clone()
        } else {
            let mut existing = grant::get_role_menu_ids(db, &tenant, role.id).await?;
            existing.retain(|id| menu_ids.members().contains(id));
            existing
        };
        grant::assign_role_menu(db, &tenant, operator.clone(), role.id, &wanted).await?;
    }
    Ok(())
}

/// 租户管理接口（Java `TenantController` 的 CRUD 部分）。`system_tenant` 不分租户。
pub(crate) struct TenantAdminService<'a> {
    ctx: &'a Ctx,
    caller: &'a Caller,
}

impl<'a> TenantAdminService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, caller: &'a Caller) -> Self {
        Self { ctx, caller }
    }

    async fn validate_name_duplicate<C: ConnectionTrait>(
        db: &C,
        name: &str,
        id: Option<i64>,
    ) -> Result<()> {
        match repo::select_by_name(db, name).await? {
            Some(tenant) if Some(tenant.id) != id => {
                Err(Error::service_args(TENANT_NAME_DUPLICATE, &[&name]))
            }
            _ => Ok(()),
        }
    }

    /// `null` 成员不参与查重（`FIND_IN_SET(NULL, websites)` 查不到行）。
    async fn validate_website_duplicate<C: ConnectionTrait>(
        db: &C,
        websites: &[Option<String>],
        id: Option<i64>,
    ) -> Result<()> {
        for website in websites.iter().flatten() {
            let found = repo::select_list_by_website(db, website).await?;
            if found.iter().any(|tenant| Some(tenant.id) != id) {
                return Err(Error::service_args(TENANT_WEBSITE_DUPLICATE, &[website]));
            }
        }
        Ok(())
    }

    async fn validate_update_tenant<C: ConnectionTrait>(
        db: &C,
        id: i64,
        lock: Option<LockType>,
    ) -> Result<tenant::Model> {
        let tenant = repo::select_by_id_with_lock(db, id, lock)
            .await?
            .ok_or_else(|| Error::service(TENANT_NOT_EXISTS))?;
        if tenant.package_id == PACKAGE_ID_SYSTEM {
            return Err(Error::service(TENANT_CAN_NOT_UPDATE_SYSTEM));
        }
        Ok(tenant)
    }

    /// Java `createTenant`（`@DSTransactional`、`@DataPermission(enable = false)`）：建租户、租户管理员角色、
    /// 授予套餐菜单、建管理员用户并关联角色；任一步失败整体回滚。提交后写角色和用户的操作日志（记在新租户下）。
    pub(super) async fn create_tenant(&self, req: TenantSaveReqVo) -> Result<i64> {
        let operator = self.caller.operator();
        let txn = self.ctx.db.begin().await?;
        let name = req.name.clone().unwrap_or_default();
        Self::validate_name_duplicate(&txn, &name, None).await?;
        let websites = req.websites.clone().unwrap_or_default();
        Self::validate_website_duplicate(&txn, &websites, None).await?;
        let package_id = req.package_id.unwrap_or_default();
        let package = package_service::valid_tenant_package(&txn, package_id, None).await?;
        let model = tenant::ActiveModel {
            id: yudao_framework::db::request_id(txn.get_database_backend(), req.id),
            name: ActiveValue::Set(name),
            contact_name: ActiveValue::Set(req.contact_name.clone().unwrap_or_default()),
            contact_mobile: ActiveValue::Set(req.contact_mobile.clone()),
            status: ActiveValue::Set(small_int(req.status.unwrap_or_default())?),
            websites: req
                .websites
                .as_ref()
                .map_or(ActiveValue::NotSet, |websites| {
                    ActiveValue::Set(Some(join_websites(websites)))
                }),
            package_id: ActiveValue::Set(package_id),
            expire_time: ActiveValue::Set(
                req.expire_time
                    .map(|time| db_expire_time(time.0))
                    .unwrap_or_default(),
            ),
            account_count: ActiveValue::Set(req.account_count.unwrap_or_default()),
            ..Default::default()
        };
        let created = repo::insert(&txn, model, operator.clone()).await?;
        let new_tenant = TenantCtx::Tenant(created.id);
        let role_req = role::RoleSaveReqVo {
            name: Some("租户管理员".to_owned()),
            code: Some(role_code::TENANT_ADMIN.to_owned()),
            sort: Some(0),
            remark: Some("系统自动生成".to_owned()),
            ..Default::default()
        };
        let (role_id, role_log) = role::service::create_role_in(
            &txn,
            &new_tenant,
            operator.clone(),
            &role_req,
            Some(role_type::SYSTEM),
        )
        .await?;
        grant::assign_role_menu(
            &txn,
            &new_tenant,
            operator.clone(),
            role_id,
            &package_service::menu_ids(&package),
        )
        .await?;
        let user_req = UserSaveReqVo {
            id: None,
            username: req.username.clone(),
            nickname: req.contact_name.clone(),
            remark: None,
            dept_id: None,
            post_ids: None,
            email: None,
            mobile: req.contact_mobile.clone(),
            sex: None,
            avatar: None,
            password: req.password.clone(),
        };
        let scope = DataScope::Ignore("Java createTenant 标注 @DataPermission(enable = false)");
        let (user_id, user_log) = crate::user::service::create_user_in(
            &txn,
            &new_tenant,
            &scope,
            operator.clone(),
            user_req,
        )
        .await?;
        grant::assign_user_role(
            &txn,
            &new_tenant,
            operator.clone(),
            user_id,
            &LongSet::from_ids([role_id]),
        )
        .await?;
        repo::update_by_id(
            &txn,
            created.id,
            vec![(Column::ContactUserId, user_id.into())],
            operator,
        )
        .await?;
        txn.commit().await?;
        operate_log::dispatch(
            &self.ctx.db,
            self.caller,
            vec![(new_tenant, role_log), (new_tenant, user_log)],
        )
        .await;
        Ok(created.id)
    }

    /// Java `updateTenant`（`@DSTransactional`）：套餐变化时同步该租户全部角色的菜单。
    pub(super) async fn update_tenant(&self, req: TenantSaveReqVo) -> Result<()> {
        let operator = self.caller.operator();
        let id = req.id.unwrap_or_default();
        // 先锁租户，再按编号共享锁新旧套餐。等待旧套餐更新提交后必须能看到刚写入的角色菜单。
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let old = Self::validate_update_tenant(&txn, id, Some(LockType::Update)).await?;
        let name = req.name.clone().unwrap_or_default();
        Self::validate_name_duplicate(&txn, &name, Some(id)).await?;
        let websites = req.websites.clone().unwrap_or_default();
        Self::validate_website_duplicate(&txn, &websites, Some(id)).await?;
        let package_id = req.package_id.unwrap_or_default();
        let package =
            package_service::valid_tenant_package(&txn, package_id, Some(old.package_id)).await?;
        let mut columns: Vec<(Column, sea_orm::Value)> = vec![
            (Column::Name, name.into()),
            (Column::PackageId, package_id.into()),
        ];
        if let Some(value) = req.contact_name {
            columns.push((Column::ContactName, value.into()));
        }
        if let Some(value) = req.contact_mobile {
            columns.push((Column::ContactMobile, value.into()));
        }
        if let Some(value) = req.status {
            columns.push((Column::Status, small_int(value)?.into()));
        }
        if let Some(value) = req.websites {
            columns.push((Column::Websites, join_websites(&value).into()));
        }
        if let Some(value) = req.expire_time {
            columns.push((Column::ExpireTime, db_expire_time(value.0).into()));
        }
        if let Some(value) = req.account_count {
            columns.push((Column::AccountCount, value.into()));
        }
        repo::update_by_id(&txn, id, columns, operator.clone()).await?;
        if old.package_id != package_id {
            update_tenant_role_menu(&txn, id, &package_service::menu_ids(&package), operator)
                .await?;
        }
        txn.commit().await?;
        Ok(())
    }

    /// Java `deleteTenant`：系统租户不能删；不级联删除租户数据（与 Java 一致）。
    pub(super) async fn delete_tenant(&self, id: i64) -> Result<()> {
        Self::validate_update_tenant(&self.ctx.db, id, None).await?;
        repo::delete_by_ids(&self.ctx.db, &[id], self.caller.operator()).await?;
        Ok(())
    }

    /// Java `deleteTenantList`：按顺序校验，`null` 成员查不到租户报不存在。
    pub(super) async fn delete_tenant_list(&self, ids: &[Option<i64>]) -> Result<()> {
        for id in ids {
            let id = id.ok_or_else(|| Error::service(TENANT_NOT_EXISTS))?;
            Self::validate_update_tenant(&self.ctx.db, id, None).await?;
        }
        repo::delete_by_ids(
            &self.ctx.db,
            &yudao_framework::db::present_ids(ids),
            self.caller.operator(),
        )
        .await?;
        Ok(())
    }

    pub(super) async fn get_tenant(&self, id: i64) -> Result<Option<tenant::Model>> {
        repo::select_by_id(&self.ctx.db, id).await
    }

    pub(super) async fn get_tenant_page(
        &self,
        page: PageParam,
        query: TenantPageQuery,
    ) -> Result<PageResult<tenant::Model>> {
        repo::select_page(&self.ctx.db, page, query).await
    }
}

/// Connector/J 和 pgjdbc 都先舍入到微秒，避免 SQLx 截断纳秒时丢失进位。
/// DATETIME(0) 的整秒舍入或截断交给数据库。
fn db_expire_time(value: chrono::NaiveDateTime) -> chrono::NaiveDateTime {
    use chrono::SubsecRound;
    value.round_subsecs(6)
}

#[cfg(test)]
mod tests {
    use super::db_expire_time;
    use chrono::{NaiveDateTime, TimeDelta};

    #[test]
    fn expire_time_rounds_to_microseconds_before_binding() {
        let start: NaiveDateTime = "2099-01-01T10:20:30".parse().unwrap();
        for (nanos, micros) in [
            (654_321_000, 654_321),
            (123_456_789, 123_457),
            (999_999_499, 999_999),
            (999_999_500, 1_000_000),
            (999_999_900, 1_000_000),
        ] {
            assert_eq!(
                db_expire_time(start + TimeDelta::nanoseconds(nanos)),
                start + TimeDelta::microseconds(micros)
            );
        }
    }
}
