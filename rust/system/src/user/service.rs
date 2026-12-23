//! Java `AdminUserServiceImpl` 的管理与个人中心部分。
//!
//! 事务边界按 rust/AGENTS.md 第 7 节：`UserService` 的写方法是最外层，开一个事务，提交成功后
//! 再清理令牌缓存、写操作日志；`*_in` 函数在调用方的事务里执行，只返回待写的日志。

use std::collections::{BTreeSet, HashMap};

use sea_orm::{ActiveValue, ConnectionTrait, IsolationLevel, TransactionTrait};
use yudao_framework::common::enums::{common_status, user_type};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::common::util::str::is_hutool_blank_text;
use yudao_framework::datapermission::DataScope;
use yudao_framework::operatelog::{Diff, OperateLog};
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::dto::{UserProfileUpdateReqVo, UserSaveReqVo};
use super::import::{
    USER_INIT_PASSWORD_KEY, UserImportResult, UserImportRow, constraint_violation_message,
    service_message,
};
use super::repo::{self, UserPageQuery};
use crate::Ctx;
use crate::dict::dict_data;
use crate::entity::user::{self, Column};
use crate::enums::error_code::{
    USER_ADMIN_NOT_ALLOW_DELETE, USER_ADMIN_NOT_ALLOW_DISABLE, USER_COUNT_MAX, USER_EMAIL_EXISTS,
    USER_IMPORT_INIT_PASSWORD, USER_IMPORT_LIST_IS_EMPTY, USER_MOBILE_EXISTS, USER_NOT_EXISTS,
    USER_PASSWORD_FAILED, USER_USERNAME_EXISTS,
};
use crate::enums::role_code;
use crate::logger::operate_log::{self, log_type};
use crate::oauth2::token::{clear_cached_tokens, remove_user_tokens};
use crate::permission::service as permission;
use crate::support::{Actor, small_int};
use crate::tenant::TenantService;
use crate::{dept, post};

/// Java `BCryptPasswordEncoder(4)`，`$2a$` 前缀与 Spring 一致。
pub(crate) fn encode_password(password: &str) -> Result<String> {
    bcrypt::hash_with_result(password, 4)
        .map(|hash| hash.format_for_version(bcrypt::Version::TwoA))
        .map_err(Error::internal)
}

const SEX_DICT: &str = "system_user_sex";

/// 校验阶段 Java 用 `DataPermissionUtils.executeIgnore` 包裹。
const VALIDATE_IGNORE: DataScope = DataScope::Ignore(
    "Java validateUserForCreateOrUpdate 在 DataPermissionUtils.executeIgnore 中执行",
);

pub(crate) struct UserService<'a> {
    ctx: &'a Ctx,
    actor: &'a Actor,
}

impl<'a> UserService<'a> {
    pub(crate) fn new(ctx: &'a Ctx, actor: &'a Actor) -> Self {
        Self { ctx, actor }
    }

    fn tenant(&self) -> &TenantCtx {
        &self.actor.caller.tenant
    }

    fn caller(&self) -> &Caller {
        &self.actor.caller
    }

    pub(crate) async fn create_user(&self, req: UserSaveReqVo) -> Result<i64> {
        let txn = self.ctx.db.begin().await?;
        let (id, log) = create_user_in(
            &txn,
            self.tenant(),
            &self.actor.scope,
            self.caller().operator(),
            req,
        )
        .await?;
        txn.commit().await?;
        operate_log::dispatch(&self.ctx.db, self.caller(), vec![(*self.tenant(), log)]).await;
        Ok(id)
    }

    /// Java `updateUser`（`@Transactional`）。
    pub(crate) async fn update_user(&self, mut req: UserSaveReqVo) -> Result<()> {
        req.password = None;
        let tenant = self.tenant();
        let scope = &self.actor.scope;
        let txn = self.ctx.db.begin().await?;
        let Some(id) = req.id else {
            // Java：编号为 null 时不查用户，唯一性、部门、岗位照常校验；随后 `WHERE id = NULL` 更新 0 行。
            // 岗位关联按 null 查不到已有的行，每次都全部插入；插入语句省略为 null 的 user_id，落到列的默认值 0
            validate_user_for_create_or_update(&txn, tenant, None, &req).await?;
            if let Some(post_ids) = &req.post_ids {
                let operator = self.caller().operator();
                repo::insert_user_posts(&txn, tenant, 0, &post_ids.ids(), operator).await?;
            }
            // 昵称或头像不为 null 时取旧用户的字段报空指针，已插入的岗位关联随事务回滚
            if req.nickname.is_some() || req.avatar.is_some() {
                return Err(Error::internal("修改用户未带编号（Java 空指针）"));
            }
            txn.commit().await?;
            // 操作日志的模板取不到旧用户，Java 不记录
            return Ok(());
        };
        let old = validate_user_for_create_or_update(&txn, tenant, Some(id), &req)
            .await?
            .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
        let mut columns: Vec<(Column, sea_orm::Value)> = Vec::new();
        if let Some(value) = req.username.clone() {
            columns.push((Column::Username, value.into()));
        }
        if let Some(value) = req.nickname.clone() {
            columns.push((Column::Nickname, value.into()));
        }
        if let Some(value) = req.remark.clone() {
            columns.push((Column::Remark, value.into()));
        }
        if let Some(value) = req.dept_id {
            columns.push((Column::DeptId, value.into()));
        }
        if let Some(value) = &req.post_ids {
            columns.push((Column::PostIds, value.to_column().into()));
        }
        if let Some(value) = req.email.clone() {
            columns.push((Column::Email, value.into()));
        }
        if let Some(value) = req.mobile.clone() {
            columns.push((Column::Mobile, value.into()));
        }
        if let Some(value) = req.sex {
            columns.push((Column::Sex, small_int(value)?.into()));
        }
        if let Some(value) = req.avatar.clone() {
            columns.push((Column::Avatar, value.into()));
        }
        repo::update_by_id(&txn, tenant, scope, id, columns, self.caller().operator()).await?;
        // 岗位关联按差集同步；请求未给岗位时按空集处理（Java 现状：关联全删，post_ids 列保留）。
        // 差集按 CollUtil.subtract 的遍历顺序，新增的关联按该顺序插入；null 成员已在校验时报岗位不存在
        let existing = LongSet::from_ids(repo::select_post_ids_by_user_id(&txn, tenant, id).await?);
        let wanted = req.post_ids.clone().unwrap_or_default();
        let create: Vec<i64> = wanted.subtract(&existing).into_iter().flatten().collect();
        let delete: Vec<i64> = existing.subtract(&wanted).into_iter().flatten().collect();
        repo::insert_user_posts(&txn, tenant, id, &create, self.caller().operator()).await?;
        repo::delete_user_posts(&txn, tenant, id, Some(&delete)).await?;
        let diff = user_diff(&txn, tenant, scope, &old, &req).await?;
        txn.commit().await?;
        let log = OperateLog {
            log_type: log_type::SYSTEM_USER,
            sub_type: "更新用户",
            biz_id: id,
            action: format!("更新了用户【{}】: {}", old.nickname, diff),
        };
        operate_log::dispatch(&self.ctx.db, self.caller(), vec![(*tenant, log)]).await;
        Ok(())
    }

    /// Java `deleteUser`（`@Transactional(isolation = READ_COMMITTED)`）。
    pub(crate) async fn delete_user(&self, id: i64) -> Result<()> {
        let tenant = self.tenant();
        let scope = &self.actor.scope;
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let user = validate_user_exists(&txn, tenant, scope, id).await?;
        validate_user_not_admin(&txn, tenant, id, USER_ADMIN_NOT_ALLOW_DELETE).await?;
        let mut tokens = Vec::new();
        let operator = self.caller().operator();
        if repo::delete_by_id(&txn, tenant, scope, id, operator.clone()).await? > 0 {
            tokens = remove_user_tokens(&txn, tenant, &[id], user_type::ADMIN, operator).await?;
        }
        permission::process_user_deleted(&txn, tenant, id).await?;
        repo::delete_user_posts(&txn, tenant, id, None).await?;
        txn.commit().await?;
        clear_cached_tokens(self.ctx, &tokens).await;
        let log = OperateLog {
            log_type: log_type::SYSTEM_USER,
            sub_type: "删除用户",
            biz_id: id,
            action: format!("删除了用户【{}】", user.nickname),
        };
        operate_log::dispatch(&self.ctx.db, self.caller(), vec![(*tenant, log)]).await;
        Ok(())
    }

    /// Java `deleteUserList`：不记操作日志、不校验存在；越权的用户删 0 行，但角色与岗位关联照删（Java 现状）。
    /// `null` 成员：查不到角色不算管理员，删除时被过滤；之后 `processUserDeleted(null)` 的
    /// `@CacheEvict` 键为 `null` 报系统异常，整体回滚。
    pub(crate) async fn delete_user_list(&self, ids: &[Option<i64>]) -> Result<()> {
        let tenant = self.tenant();
        let scope = &self.actor.scope;
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let present = yudao_framework::db::present_ids(ids);
        for id in &present {
            validate_user_not_admin(&txn, tenant, *id, USER_ADMIN_NOT_ALLOW_DELETE).await?;
        }
        let sorted: BTreeSet<i64> = present.iter().copied().collect();
        let mut deleted = Vec::new();
        let operator = self.caller().operator();
        for id in &sorted {
            if repo::delete_by_id(&txn, tenant, scope, *id, operator.clone()).await? > 0 {
                deleted.push(*id);
            }
        }
        let tokens = remove_user_tokens(&txn, tenant, &deleted, user_type::ADMIN, operator).await?;
        if present.len() != ids.len() {
            return Err(Error::internal(
                "Null key returned for cache operation (processUserDeleted)",
            ));
        }
        for id in &present {
            permission::process_user_deleted(&txn, tenant, *id).await?;
            repo::delete_user_posts(&txn, tenant, *id, None).await?;
        }
        txn.commit().await?;
        clear_cached_tokens(self.ctx, &tokens).await;
        Ok(())
    }

    /// Java `updateUserPassword(id, password)`：没有事务，不吊销令牌。
    pub(crate) async fn update_user_password(&self, id: i64, password: &str) -> Result<()> {
        let tenant = self.tenant();
        let user = validate_user_exists(&self.ctx.db, tenant, &self.actor.scope, id).await?;
        let encoded = encode_password(password)?;
        repo::update_by_id(
            &self.ctx.db,
            tenant,
            &self.actor.scope,
            id,
            vec![(Column::Password, encoded.into())],
            self.caller().operator(),
        )
        .await?;
        let log = OperateLog {
            log_type: log_type::SYSTEM_USER,
            sub_type: "重置用户密码",
            biz_id: id,
            action: format!("重置了用户【{}】的密码", user.nickname),
        };
        operate_log::dispatch(&self.ctx.db, self.caller(), vec![(*tenant, log)]).await;
        Ok(())
    }

    /// Java `updateUserStatus`（`READ_COMMITTED`）：禁用时校验管理员并吊销令牌；没有操作日志。
    pub(crate) async fn update_user_status(&self, id: i64, status: i16) -> Result<()> {
        let tenant = self.tenant();
        let scope = &self.actor.scope;
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        validate_user_exists(&txn, tenant, scope, id).await?;
        if status == common_status::DISABLE {
            validate_user_not_admin(&txn, tenant, id, USER_ADMIN_NOT_ALLOW_DISABLE).await?;
        }
        let rows = repo::update_by_id(
            &txn,
            tenant,
            scope,
            id,
            vec![(Column::Status, status.into())],
            self.caller().operator(),
        )
        .await?;
        let mut tokens = Vec::new();
        if rows > 0 && status == common_status::DISABLE {
            tokens = remove_user_tokens(
                &txn,
                tenant,
                &[id],
                user_type::ADMIN,
                self.caller().operator(),
            )
            .await?;
        }
        txn.commit().await?;
        clear_cached_tokens(self.ctx, &tokens).await;
        Ok(())
    }

    pub(crate) async fn get_user(&self, id: i64) -> Result<Option<user::Model>> {
        repo::select_by_id_scoped(&self.ctx.db, self.tenant(), &self.actor.scope, id).await
    }

    pub(crate) async fn get_user_list(&self, ids: &[i64]) -> Result<Vec<user::Model>> {
        repo::select_by_ids(&self.ctx.db, self.tenant(), &self.actor.scope, ids).await
    }

    /// Java `getUserPage`：按角色筛选时先取用户编号；按部门筛选时包含子部门。
    pub(crate) async fn get_user_page(
        &self,
        page: PageParam,
        mut query: UserPageQuery,
        dept_id: Option<i64>,
        role_id: Option<i64>,
    ) -> Result<PageResult<user::Model>> {
        let db = &self.ctx.db;
        if let Some(role_id) = role_id {
            let ids = permission::get_user_ids_by_role_ids(db, self.tenant(), &[role_id]).await?;
            if ids.is_empty() {
                return Ok(PageResult::empty());
            }
            query.user_ids = Some(ids.into_iter().collect());
        }
        if let Some(dept_id) = dept_id {
            let mut ids: Vec<i64> =
                dept::service::get_child_dept_list(db, self.tenant(), &self.actor.scope, dept_id)
                    .await?
                    .into_iter()
                    .map(|dept| dept.id)
                    .collect();
            ids.push(dept_id);
            query.dept_ids = Some(ids);
        }
        repo::select_page(db, self.tenant(), &self.actor.scope, page, query).await
    }

    pub(crate) async fn get_simple_user_list(
        &self,
        dept_id: Option<i64>,
    ) -> Result<Vec<user::Model>> {
        repo::select_simple_list(
            &self.ctx.db,
            self.tenant(),
            &self.actor.scope,
            common_status::ENABLE,
            dept_id,
        )
        .await
    }

    pub(crate) async fn get_user_list_by_nickname(
        &self,
        nickname: &str,
    ) -> Result<Vec<user::Model>> {
        repo::select_list_by_nickname(&self.ctx.db, self.tenant(), &self.actor.scope, nickname)
            .await
    }

    /// 拼接部门名（`getDeptMap`，受部门数据范围约束）。
    pub(crate) async fn dept_names(&self, users: &[user::Model]) -> Result<HashMap<i64, String>> {
        let ids: Vec<i64> = users.iter().filter_map(|user| user.dept_id).collect();
        Ok(
            dept::service::get_dept_map(&self.ctx.db, self.tenant(), &self.actor.scope, &ids)
                .await?
                .into_iter()
                .map(|(id, dept)| (id, dept.name))
                .collect(),
        )
    }

    /// Java `importUserList`（`READ_COMMITTED` 事务）：逐行校验后创建或更新，失败原因按用户名
    /// （校验失败且用户名为空时按「第 N 行」）记录；禁用的用户在事务内吊销令牌，提交后清缓存。
    /// 没有操作日志，不检查租户账号额度（Java 现状）。
    pub(crate) async fn import_user_list(
        &self,
        rows: Vec<UserImportRow>,
        update_support: bool,
    ) -> Result<UserImportResult> {
        if rows.is_empty() {
            return Err(Error::service(USER_IMPORT_LIST_IS_EMPTY));
        }
        let tenant = self.tenant();
        let scope = &self.actor.scope;
        let operator = self.caller().operator();
        let txn = self
            .ctx
            .db
            .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
            .await?;
        let init_password =
            yudao_module_infra::api::get_config_value_by_key(&txn, USER_INIT_PASSWORD_KEY)
                .await?
                .filter(|password| !password.is_empty())
                .ok_or_else(|| Error::service(USER_IMPORT_INIT_PASSWORD))?;
        let mut result = UserImportResult::default();
        let mut disabled = Vec::new();
        for (index, row) in rows.into_iter().enumerate() {
            // 2.1.1 字段校验：按 UserSaveReqVO，密码取初始密码
            let mut req = row.to_save_req();
            req.password = Some(init_password.clone());
            if let Err(errors) = validator::Validate::validate(&req) {
                let key = row
                    .username
                    .clone()
                    .filter(|name| !is_hutool_blank_text(name))
                    .unwrap_or_else(|| format!("第 {} 行", index + 1));
                result.fail(key, constraint_violation_message(&errors));
                continue;
            }
            // 校验通过时用户名非空
            let username = row.username.clone().unwrap_or_default();
            // 2.1.2 手机、邮箱唯一与部门可用（Java 传入的 username、postIds 为 null）
            req.username = None;
            req.password = None;
            if let Some(message) =
                service_message(validate_user_for_create_or_update(&txn, tenant, None, &req).await)?
            {
                result.fail(username, message);
                continue;
            }
            // 2.2.1 不存在时插入（Java selectByUsername 受数据权限约束）
            let existing =
                repo::select_one_by(&txn, tenant, scope, Column::Username, &username).await?;
            let Some(existing) = existing else {
                // 数据权限外已有同名账号：不再插入重复账号（见 rust/DIFF.md）
                if repo::select_one_by(&txn, tenant, &VALIDATE_IGNORE, Column::Username, &username)
                    .await?
                    .is_some()
                {
                    result.fail(username, USER_USERNAME_EXISTS.msg.to_owned());
                    continue;
                }
                let model = row.to_insert_model(encode_password(&init_password)?)?;
                repo::insert(&txn, tenant, model, operator.clone()).await?;
                result.create_usernames.push(username);
                continue;
            };
            // 2.2.2 已存在且不支持更新
            if !update_support {
                result.fail(username, USER_USERNAME_EXISTS.msg.to_owned());
                continue;
            }
            // 2.2.3 管理员不能禁用
            let disable = row.status == Some(i32::from(common_status::DISABLE));
            if disable
                && let Some(message) = service_message(
                    validate_user_not_admin(
                        &txn,
                        tenant,
                        existing.id,
                        USER_ADMIN_NOT_ALLOW_DISABLE,
                    )
                    .await,
                )?
            {
                result.fail(username, message);
                continue;
            }
            // 2.2.4 更新非空字段
            let updated = repo::update_by_id(
                &txn,
                tenant,
                scope,
                existing.id,
                row.update_columns()?,
                operator.clone(),
            )
            .await?;
            if updated > 0 && disable && !disabled.contains(&existing.id) {
                disabled.push(existing.id);
            }
            result.update_usernames.push(username);
        }
        let tokens =
            remove_user_tokens(&txn, tenant, &disabled, user_type::ADMIN, operator).await?;
        txn.commit().await?;
        clear_cached_tokens(self.ctx, &tokens).await;
        Ok(result)
    }

    /// Java `updateUserProfile`：没有事务；先校验邮箱再校验手机。
    pub(crate) async fn update_user_profile(&self, req: UserProfileUpdateReqVo) -> Result<()> {
        let db = &self.ctx.db;
        let id = self.caller().user.id;
        let scope = &self.actor.scope;
        validate_user_exists(db, self.tenant(), scope, id).await?;
        validate_unique(
            db,
            self.tenant(),
            scope,
            Some(id),
            Column::Email,
            req.email.as_deref(),
            USER_EMAIL_EXISTS,
        )
        .await?;
        validate_unique(
            db,
            self.tenant(),
            scope,
            Some(id),
            Column::Mobile,
            req.mobile.as_deref(),
            USER_MOBILE_EXISTS,
        )
        .await?;
        let mut columns: Vec<(Column, sea_orm::Value)> = Vec::new();
        for (column, value) in [
            (Column::Nickname, req.nickname),
            (Column::Email, req.email),
            (Column::Mobile, req.mobile),
            (Column::Avatar, req.avatar),
        ] {
            if let Some(value) = value {
                columns.push((column, value.into()));
            }
        }
        if let Some(sex) = req.sex {
            columns.push((Column::Sex, small_int(sex)?.into()));
        }
        repo::update_by_id(
            db,
            self.tenant(),
            scope,
            id,
            columns,
            self.caller().operator(),
        )
        .await?;
        Ok(())
    }

    /// Java `updateUserPassword(id, reqVO)`：校验旧密码；不吊销令牌，不记操作日志。
    pub(crate) async fn update_user_profile_password(
        &self,
        old_password: &str,
        new_password: &str,
    ) -> Result<()> {
        let db = &self.ctx.db;
        let id = self.caller().user.id;
        let user = repo::select_by_id_scoped(db, self.tenant(), &self.actor.scope, id)
            .await?
            .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
        if !bcrypt::verify(old_password, &user.password).unwrap_or(false) {
            return Err(Error::service(USER_PASSWORD_FAILED));
        }
        let encoded = encode_password(new_password)?;
        repo::update_by_id(
            db,
            self.tenant(),
            &self.actor.scope,
            id,
            vec![(Column::Password, encoded.into())],
            self.caller().operator(),
        )
        .await?;
        Ok(())
    }
}

/// Java `createUser`（在调用方事务内）：先检查租户账号额度，再校验，最后写用户和岗位关联。
pub(crate) async fn create_user_in<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    operator: Option<String>,
    req: UserSaveReqVo,
) -> Result<(i64, OperateLog)> {
    // Java handleTenantInfo：用户数带数据权限计数（Java 现状）
    if let Some(tenant_id) = tenant.id() {
        let info = TenantService::get_tenant_in(db, tenant_id).await?;
        let count = repo::count(db, tenant, scope).await?;
        if count >= u64::try_from(info.account_count).unwrap_or(0) {
            return Err(Error::service_args(USER_COUNT_MAX, &[&info.account_count]));
        }
    }
    validate_user_for_create_or_update(db, tenant, None, &req).await?;
    // Java BCryptPasswordEncoder#encode(null) 抛 IllegalArgumentException：请求带 id 时 `isPasswordValid` 放行空密码，
    // 走到这里报系统异常，调用方事务整体回滚（创建租户不带账号同理）
    let Some(raw_password) = req.password.as_deref() else {
        return Err(Error::internal("rawPassword cannot be null"));
    };
    let password = encode_password(raw_password)?;
    let set = |value: Option<String>| {
        value.map_or(ActiveValue::NotSet, |value| ActiveValue::Set(Some(value)))
    };
    let model = user::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        username: ActiveValue::Set(req.username.clone().unwrap_or_default()),
        password: ActiveValue::Set(password),
        nickname: req
            .nickname
            .clone()
            .map_or(ActiveValue::NotSet, ActiveValue::Set),
        remark: set(req.remark.clone()),
        dept_id: req
            .dept_id
            .map_or(ActiveValue::NotSet, |id| ActiveValue::Set(Some(id))),
        post_ids: set(req.post_ids.as_ref().map(LongSet::to_column)),
        email: set(req.email.clone()),
        mobile: set(req.mobile.clone()),
        sex: match req.sex {
            Some(sex) => ActiveValue::Set(Some(small_int(sex)?)),
            None => ActiveValue::NotSet,
        },
        avatar: set(req.avatar.clone()),
        status: ActiveValue::Set(common_status::ENABLE),
        ..Default::default()
    };
    let created = repo::insert(db, tenant, model, operator.clone()).await?;
    if let Some(post_ids) = &req.post_ids {
        repo::insert_user_posts(db, tenant, created.id, &post_ids.ids(), operator).await?;
    }
    let log = OperateLog {
        log_type: log_type::SYSTEM_USER,
        sub_type: "创建用户",
        biz_id: created.id,
        action: format!("创建了用户【{}】", created.nickname),
    };
    Ok((created.id, log))
}

/// Java `validateUserForCreateOrUpdate`：整体忽略数据权限。依次校验用户存在、账号、手机、邮箱唯一，部门、岗位可用。
async fn validate_user_for_create_or_update<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: Option<i64>,
    req: &UserSaveReqVo,
) -> Result<Option<user::Model>> {
    let scope = &VALIDATE_IGNORE;
    let old = match id {
        Some(id) => Some(validate_user_exists(db, tenant, scope, id).await?),
        None => None,
    };
    validate_unique(
        db,
        tenant,
        scope,
        id,
        Column::Username,
        req.username.as_deref(),
        USER_USERNAME_EXISTS,
    )
    .await?;
    validate_unique(
        db,
        tenant,
        scope,
        id,
        Column::Mobile,
        req.mobile.as_deref(),
        USER_MOBILE_EXISTS,
    )
    .await?;
    validate_unique(
        db,
        tenant,
        scope,
        id,
        Column::Email,
        req.email.as_deref(),
        USER_EMAIL_EXISTS,
    )
    .await?;
    if let Some(dept_id) = req.dept_id {
        dept::service::validate_dept_list(db, tenant, scope, &[dept_id]).await?;
    }
    if let Some(post_ids) = &req.post_ids {
        post::service::validate_post_list(db, tenant, post_ids.members()).await?;
    }
    Ok(old)
}

/// 唯一性校验：空白跳过；同值记录存在且不是自己时报错。
async fn validate_unique<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: Option<i64>,
    column: Column,
    value: Option<&str>,
    error: yudao_framework::ErrorCode,
) -> Result<()> {
    let Some(value) = value.filter(|value| !is_hutool_blank_text(value)) else {
        return Ok(());
    };
    match repo::select_one_by(db, tenant, scope, column, value).await? {
        Some(user) if Some(user.id) != id => Err(Error::service(error)),
        _ => Ok(()),
    }
}

async fn validate_user_exists<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    id: i64,
) -> Result<user::Model> {
    repo::select_by_id_scoped(db, tenant, scope, id)
        .await?
        .ok_or_else(|| Error::service(USER_NOT_EXISTS))
}

/// 用户拥有超级管理员或租户管理员角色时报错（不看角色状态）。
async fn validate_user_not_admin<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    error: yudao_framework::ErrorCode,
) -> Result<()> {
    let role_ids = permission::user_role_ids(db, tenant, id).await?;
    let roles = permission::roles_by_ids(db, tenant, &role_ids).await?;
    if roles
        .iter()
        .any(|role| role.code == role_code::SUPER_ADMIN || role.code == role_code::TENANT_ADMIN)
    {
        return Err(Error::service(error));
    }
    Ok(())
}

/// `{_DIFF{#updateReqVO}}`：旧值取自数据库中的用户，新值取自请求。
async fn user_diff<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    scope: &DataScope,
    old: &user::Model,
    req: &UserSaveReqVo,
) -> Result<String> {
    let mut diff = Diff::new();
    diff.scalar(
        "username",
        "用户账号",
        Some(old.username.clone()),
        req.username.clone(),
    )
    .scalar(
        "nickname",
        "用户昵称",
        Some(old.nickname.clone()),
        req.nickname.clone(),
    )
    .scalar("remark", "备注", old.remark.clone(), req.remark.clone())
    .scalar("email", "用户邮箱", old.email.clone(), req.email.clone())
    .scalar("mobile", "手机号码", old.mobile.clone(), req.mobile.clone())
    .scalar("avatar", "用户头像", old.avatar.clone(), req.avatar.clone());
    // 部门（DeptParseFunction）
    let dept_ids: Vec<i64> = old.dept_id.into_iter().chain(req.dept_id).collect();
    let depts = dept::service::get_dept_map(db, tenant, scope, &dept_ids).await?;
    let dept_name = |id: Option<i64>| {
        id.and_then(|id| depts.get(&id))
            .map(|dept| dept.name.clone())
            .unwrap_or_default()
    };
    diff.scalar_shown(
        "deptId",
        "部门",
        old.dept_id.map(|id| id.to_string()),
        req.dept_id.map(|id| id.to_string()),
        dept_name(old.dept_id),
        dept_name(req.dept_id),
    );
    // 性别（SexParseFunction：字典 system_user_sex）
    let old_sex = old.sex.map(|sex| sex.to_string());
    let new_sex = req.sex.map(|sex| sex.to_string());
    let label = |value: &Option<String>| {
        let value = value.clone();
        async move {
            match value {
                Some(value) => {
                    dict_data::service::parse_dict_data_label(db, SEX_DICT, &value).await
                }
                None => Ok(String::new()),
            }
        }
    };
    let old_label = label(&old_sex).await?;
    let new_label = label(&new_sex).await?;
    diff.scalar_shown("sex", "用户性别", old_sex, new_sex, old_label, new_label);
    // 岗位（PostParseFunction），集合差异
    let old_posts = crate::support::parse_long_set(old.post_ids.as_deref());
    let new_posts: BTreeSet<i64> = req
        .post_ids
        .as_ref()
        .map(|ids| ids.ids().into_iter().collect())
        .unwrap_or_default();
    let added: Vec<i64> = new_posts.difference(&old_posts).copied().collect();
    let removed: Vec<i64> = old_posts.difference(&new_posts).copied().collect();
    let all: Vec<i64> = added.iter().chain(&removed).copied().collect();
    let posts = post::service::get_post_list(db, tenant, &all).await?;
    let post_name = |id: &i64| {
        posts
            .iter()
            .find(|post| post.id == *id)
            .map(|post| post.name.clone())
            .unwrap_or_default()
    };
    diff.set(
        "postIds",
        "岗位",
        added.iter().map(post_name).collect(),
        removed.iter().map(post_name).collect(),
    );
    Ok(diff.finish())
}
