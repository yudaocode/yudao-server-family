//! Java `MenuServiceImpl` 的管理部分。
//!
//! 与 Java 的差异：`permission_menu_ids`、`menu_role_ids` 缓存不实现，权限判定每次查库。

use sea_orm::{ActiveValue, TransactionTrait};
use yudao_framework::common::util::str::is_hutool_blank_text;
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::MenuSaveVo;
use super::repo;
use crate::Ctx;
use crate::entity::menu::{self, Column};
use crate::enums::error_code::{
    MENU_COMPONENT_NAME_DUPLICATE, MENU_EXISTS_CHILDREN, MENU_NAME_DUPLICATE, MENU_NOT_EXISTS,
    MENU_PARENT_ERROR, MENU_PARENT_NOT_DIR_OR_MENU, MENU_PARENT_NOT_EXISTS,
};
use crate::enums::{menu_type, role_code};
use crate::permission::service as permission;
use crate::support::small_int;
use crate::tenant::service as tenant_service;

pub(super) struct MenuService<'a> {
    ctx: &'a Ctx,
    caller: &'a Caller,
}

impl<'a> MenuService<'a> {
    pub(super) fn new(ctx: &'a Ctx, caller: &'a Caller) -> Self {
        Self { ctx, caller }
    }

    async fn validate(&self, id: Option<i64>, req: &MenuSaveVo) -> Result<()> {
        let db = &self.ctx.db;
        let parent_id = req.parent_id.unwrap_or_default();
        // validateParentMenu
        if parent_id != menu_type::ID_ROOT {
            if id == Some(parent_id) {
                return Err(Error::service(MENU_PARENT_ERROR));
            }
            let parent = repo::select_by_id(db, parent_id)
                .await?
                .ok_or_else(|| Error::service(MENU_PARENT_NOT_EXISTS))?;
            if parent.r#type != menu_type::DIR && parent.r#type != menu_type::MENU {
                return Err(Error::service(MENU_PARENT_NOT_DIR_OR_MENU));
            }
        }
        // validateMenuName：同一父菜单下名称唯一
        if let Some(menu) = repo::select_by_parent_id_and_name(
            db,
            parent_id,
            req.name.as_deref().unwrap_or_default(),
        )
        .await?
            && Some(menu.id) != id
        {
            return Err(Error::service(MENU_NAME_DUPLICATE));
        }
        // validateMenuComponentName：全局唯一，空白跳过
        if let Some(component_name) = req
            .component_name
            .as_deref()
            .filter(|value| !is_hutool_blank_text(value))
            && let Some(menu) = repo::select_by_component_name(db, component_name).await?
            && Some(menu.id) != id
        {
            return Err(Error::service(MENU_COMPONENT_NAME_DUPLICATE));
        }
        Ok(())
    }

    /// Java `initMenuProperty`：按钮清空组件、组件名、图标、路由。
    fn init_menu_property(req: &mut MenuSaveVo) {
        if req.r#type == Some(menu_type::BUTTON.into()) {
            req.component = Some(String::new());
            req.component_name = Some(String::new());
            req.icon = Some(String::new());
            req.path = Some(String::new());
        }
    }

    pub(super) async fn create_menu(&self, mut req: MenuSaveVo) -> Result<i64> {
        self.validate(None, &req).await?;
        Self::init_menu_property(&mut req);
        let set = |value: Option<String>| {
            value.map_or(ActiveValue::NotSet, |value| ActiveValue::Set(Some(value)))
        };
        let flag = |value: Option<bool>| value.map_or(ActiveValue::NotSet, ActiveValue::Set);
        let model = menu::ActiveModel {
            id: yudao_framework::db::request_id(self.ctx.db.get_database_backend(), req.id),
            name: ActiveValue::Set(req.name.unwrap_or_default()),
            permission: req.permission.map_or(ActiveValue::NotSet, ActiveValue::Set),
            r#type: ActiveValue::Set(small_int(req.r#type.unwrap_or_default())?),
            sort: ActiveValue::Set(req.sort.unwrap_or_default()),
            parent_id: ActiveValue::Set(req.parent_id.unwrap_or_default()),
            path: set(req.path),
            icon: set(req.icon),
            component: set(req.component),
            component_name: set(req.component_name),
            status: ActiveValue::Set(small_int(req.status.unwrap_or_default())?),
            visible: flag(req.visible),
            keep_alive: flag(req.keep_alive),
            always_show: flag(req.always_show),
            ..Default::default()
        };
        Ok(repo::insert(&self.ctx.db, model, self.caller.operator())
            .await?
            .id)
    }

    pub(super) async fn update_menu(&self, mut req: MenuSaveVo) -> Result<()> {
        let id = req.id.unwrap_or_default();
        if repo::select_by_id(&self.ctx.db, id).await?.is_none() {
            return Err(Error::service(MENU_NOT_EXISTS));
        }
        self.validate(Some(id), &req).await?;
        Self::init_menu_property(&mut req);
        let mut columns: Vec<(Column, sea_orm::Value)> = Vec::new();
        for (column, value) in [
            (Column::Name, req.name),
            (Column::Permission, req.permission),
            (Column::Path, req.path),
            (Column::Icon, req.icon),
            (Column::Component, req.component),
            (Column::ComponentName, req.component_name),
        ] {
            if let Some(value) = value {
                columns.push((column, value.into()));
            }
        }
        if let Some(value) = req.r#type {
            columns.push((Column::Type, small_int(value)?.into()));
        }
        if let Some(value) = req.sort {
            columns.push((Column::Sort, value.into()));
        }
        if let Some(value) = req.parent_id {
            columns.push((Column::ParentId, value.into()));
        }
        if let Some(value) = req.status {
            columns.push((Column::Status, small_int(value)?.into()));
        }
        for (column, value) in [
            (Column::Visible, req.visible),
            (Column::KeepAlive, req.keep_alive),
            (Column::AlwaysShow, req.always_show),
        ] {
            if let Some(value) = value {
                columns.push((column, value.into()));
            }
        }
        repo::update_by_id(&self.ctx.db, id, columns, self.caller.operator()).await?;
        Ok(())
    }

    /// Java `deleteMenu`（`@Transactional`）：先查子菜单再查存在；删除当前租户内的角色菜单关联。
    pub(super) async fn delete_menu(&self, id: i64) -> Result<()> {
        let txn = self.ctx.db.begin().await?;
        if repo::count_by_parent_id(&txn, id).await? > 0 {
            return Err(Error::service(MENU_EXISTS_CHILDREN));
        }
        if repo::select_by_id(&txn, id).await?.is_none() {
            return Err(Error::service(MENU_NOT_EXISTS));
        }
        repo::delete_by_ids(&txn, &[id], self.caller.operator()).await?;
        permission::process_menu_deleted(&txn, &self.caller.tenant, id).await?;
        txn.commit().await?;
        Ok(())
    }

    /// Java `deleteMenuList`。`null` 成员：`parent_id = null` 数不到子菜单，删除也匹配不到；
    /// 之后 `processMenuDeleted(null)` 的 `@CacheEvict` 键为 `null` 报系统异常，整体回滚。
    pub(super) async fn delete_menu_list(&self, ids: &[Option<i64>]) -> Result<()> {
        let txn = self.ctx.db.begin().await?;
        let present = yudao_framework::db::present_ids(ids);
        for id in &present {
            if repo::count_by_parent_id(&txn, *id).await? > 0 {
                return Err(Error::service(MENU_EXISTS_CHILDREN));
            }
        }
        repo::delete_by_ids(&txn, &present, self.caller.operator()).await?;
        if present.len() != ids.len() {
            return Err(Error::internal(
                "Null key returned for cache operation (processMenuDeleted)",
            ));
        }
        for id in &present {
            permission::process_menu_deleted(&txn, &self.caller.tenant, *id).await?;
        }
        txn.commit().await?;
        Ok(())
    }

    pub(super) async fn get_menu(&self, id: i64) -> Result<Option<menu::Model>> {
        repo::select_by_id(&self.ctx.db, id).await
    }

    /// Java `getMenuListByTenant`：登录租户里是超级管理员时返回全部，否则按当前（访问）租户的套餐过滤。
    pub(super) async fn get_menu_list_by_tenant(
        &self,
        name: Option<&str>,
        status: Option<i32>,
    ) -> Result<Vec<menu::Model>> {
        let db = &self.ctx.db;
        let mut menus = repo::select_list(db, name, status).await?;
        let login_tenant = TenantCtx::Tenant(self.caller.user.tenant_id);
        if permission::has_any_roles(
            db,
            &login_tenant,
            self.caller.user.id,
            &[role_code::SUPER_ADMIN],
        )
        .await?
        {
            return Ok(menus);
        }
        if let Some(tenant_id) = self.caller.tenant.id()
            && let Some(allowed) = tenant_service::get_tenant_menu_ids(db, tenant_id, None).await?
        {
            menus.retain(|menu| allowed.contains(menu.id));
        }
        Ok(menus)
    }
}
