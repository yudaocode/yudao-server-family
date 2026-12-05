//! Java `SocialClientServiceImpl`（授权部分与社交客户端 CRUD）与 `SocialUserServiceImpl`。
//!
//! 三张表都按租户隔离（见各 entity 文档）。社交用户与绑定表的主键在 MySQL 是无符号的，查询经
//! [`signed_id_select`]。
//!
//! 与 Java 的差异：
//! - 凭据只取启用的社交客户端，不合并 yaml 的全局配置（见 [`super::provider`]）；
//! - 支付宝小程序不支持，配置完整时报「暂不支持支付宝小程序授权」；
//! - 绑定（Java `@Transactional` 覆盖整个过程）先在事务外向平台换取用户，再在一个事务里保存社交用户、删除旧绑定、
//!   插入新绑定，避免事务跨网络请求；
//! - 社交用户的昵称、头像、令牌与原始数据超过列宽时按字符截断（Java 写库失败）；昵称为空时插入空串（Java 因列非空
//!   写库失败）。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter,
    QueryOrder, QuerySelect, TransactionTrait,
};
use yudao_framework::db::{mark_deleted, not_deleted, select_one, signed_id_select};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::{PageParam, PageResult, paginate};
use yudao_framework::{Error, Result};

use super::dto::SocialClientSaveReqVo;
use super::provider::{AuthConfig, AuthRequest, AuthUser, Source};
use crate::Ctx;
use crate::entity::{social_client, social_user, social_user_bind};
use crate::enums::common_status;
use crate::error_code::{
    SOCIAL_CLIENT_NOT_EXISTS, SOCIAL_CLIENT_UNIQUE, SOCIAL_USER_AUTH_FAILURE, SOCIAL_USER_NOT_FOUND,
};

/// 社交用户各列的最大字符数（`system_social_user`）。
const NICKNAME_MAX_CHARS: usize = 32;
const AVATAR_MAX_CHARS: usize = 255;
const TOKEN_MAX_CHARS: usize = 256;
const RAW_INFO_MAX_CHARS: usize = 1024;

fn auth_failure(reason: &str) -> Error {
    Error::service_args(SOCIAL_USER_AUTH_FAILURE, &[&reason])
}

fn clip(value: String, max_chars: usize) -> String {
    match value.char_indices().nth(max_chars) {
        Some((index, _)) => value[..index].to_string(),
        None => value,
    }
}

// ========== 社交客户端 ==========

fn client_scoped(tenant: &TenantCtx) -> sea_orm::Select<social_client::Entity> {
    social_client::Entity::find()
        .filter(tenant.condition(social_client::Column::TenantId))
        .filter(not_deleted(social_client::Entity))
}

/// `SocialClientMapper#selectBySocialTypeAndUserType`（`selectOne`，不看状态）。
async fn select_client_by_type<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i32,
) -> Result<Option<social_client::Model>> {
    select_one(
        client_scoped(tenant)
            .filter(social_client::Column::SocialType.eq(social_type))
            .filter(social_client::Column::UserType.eq(user_type)),
        db,
    )
    .await
}

pub(super) async fn get_social_client<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<social_client::Model>> {
    Ok(client_scoped(tenant)
        .filter(social_client::Column::Id.eq(id))
        .one(db)
        .await?)
}

async fn validate_client_exists<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: Option<i64>,
) -> Result<()> {
    let Some(id) = id else {
        return Err(Error::service(SOCIAL_CLIENT_NOT_EXISTS));
    };
    if get_social_client(db, tenant, id).await?.is_none() {
        return Err(Error::service(SOCIAL_CLIENT_NOT_EXISTS));
    }
    Ok(())
}

async fn validate_client_unique<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: Option<i64>,
    user_type: i32,
    social_type: i32,
) -> Result<()> {
    let Some(client) = select_client_by_type(db, tenant, social_type, user_type).await? else {
        return Ok(());
    };
    if id != Some(client.id) {
        return Err(Error::service(SOCIAL_CLIENT_UNIQUE));
    }
    Ok(())
}

pub(super) async fn create_social_client<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: SocialClientSaveReqVo,
) -> Result<i64> {
    let social_type = req.social_type.unwrap_or_default();
    let user_type = req.user_type.unwrap_or_default();
    validate_client_unique(db, tenant, None, user_type, social_type).await?;
    let now = yudao_framework::time::now();
    let model = social_client::ActiveModel {
        name: Set(req.name.unwrap_or_default()),
        social_type: Set(social_type as i16),
        user_type: Set(user_type as i16),
        client_id: Set(req.client_id.unwrap_or_default()),
        client_secret: Set(req.client_secret.unwrap_or_default()),
        agent_id: Set(req.agent_id),
        public_key: Set(req.public_key),
        status: Set(req.status.unwrap_or_default() as i16),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    Ok(social_client::Entity::insert(model)
        .exec(db)
        .await?
        .last_insert_id)
}

/// `updateById`：为空的字段不更新（`agentId`、`publicKey` 置空不生效，与 Java 一致）。
pub(super) async fn update_social_client<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: SocialClientSaveReqVo,
) -> Result<()> {
    validate_client_exists(db, tenant, req.id).await?;
    validate_client_unique(
        db,
        tenant,
        req.id,
        req.user_type.unwrap_or_default(),
        req.social_type.unwrap_or_default(),
    )
    .await?;
    use social_client::Column;
    let mut update = social_client::Entity::update_many()
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::time::now()),
        );
    if let Some(name) = req.name {
        update = update.col_expr(Column::Name, Expr::value(name));
    }
    if let Some(value) = req.social_type {
        update = update.col_expr(Column::SocialType, Expr::value(value as i16));
    }
    if let Some(value) = req.user_type {
        update = update.col_expr(Column::UserType, Expr::value(value as i16));
    }
    if let Some(value) = req.client_id {
        update = update.col_expr(Column::ClientId, Expr::value(value));
    }
    if let Some(value) = req.client_secret {
        update = update.col_expr(Column::ClientSecret, Expr::value(value));
    }
    if let Some(value) = req.agent_id {
        update = update.col_expr(Column::AgentId, Expr::value(value));
    }
    if let Some(value) = req.public_key {
        update = update.col_expr(Column::PublicKey, Expr::value(value));
    }
    if let Some(value) = req.status {
        update = update.col_expr(Column::Status, Expr::value(value as i16));
    }
    update
        .filter(Column::Id.eq(req.id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(social_client::Entity))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_social_client<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<()> {
    validate_client_exists(db, tenant, Some(id)).await?;
    delete_social_client_list(db, tenant, &[id]).await
}

pub(super) async fn delete_social_client_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(social_client::Entity::update_many())
        .filter(social_client::Column::Id.is_in(ids.iter().copied()))
        .filter(tenant.condition(social_client::Column::TenantId))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) struct SocialClientPageQuery {
    pub name: Option<String>,
    pub social_type: Option<i32>,
    pub user_type: Option<i32>,
    pub client_id: Option<String>,
    pub status: Option<i32>,
}

/// `name LIKE`、`socialType =`、`userType =`、`clientId LIKE`、`status =`，`ORDER BY id DESC`。
pub(super) async fn get_social_client_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    query: SocialClientPageQuery,
) -> Result<PageResult<social_client::Model>> {
    use social_client::Column;
    let mut select = client_scoped(tenant);
    if let Some(name) = query.name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(value) = query.social_type {
        select = select.filter(Column::SocialType.eq(value));
    }
    if let Some(value) = query.user_type {
        select = select.filter(Column::UserType.eq(value));
    }
    if let Some(value) = query.client_id.filter(|value| !value.is_empty()) {
        select = select.filter(Column::ClientId.contains(value));
    }
    if let Some(value) = query.status {
        select = select.filter(Column::Status.eq(value));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

// ========== 授权 ==========

fn is_blank(value: &str) -> bool {
    value.trim().is_empty()
}

/// Java `buildAuthRequest`：社交平台 → 启用且配置完整的社交客户端 → 构造请求（凭据、回调地址校验失败按授权失败返回）。
async fn build_auth_request<'a>(
    ctx: &'a Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    redirect_uri: Option<String>,
) -> Result<(Source, AuthRequest<'a>)> {
    let Some(source) = Source::of(social_type) else {
        return Err(auth_failure("社交平台未开启"));
    };
    let client = select_client_by_type(&ctx.db, tenant, social_type, user_type.into())
        .await?
        .filter(|client| client.status == common_status::ENABLE);
    let Some(client) = client else {
        return Err(auth_failure("社交平台未配置"));
    };
    let mut complete = !is_blank(&client.client_id) && !is_blank(&client.client_secret);
    if source == Source::WeChatEnterprise {
        complete = complete && client.agent_id.as_deref().is_some_and(|id| !is_blank(id));
    }
    if source == Source::Alipay {
        complete = complete
            && client
                .public_key
                .as_deref()
                .is_some_and(|key| !is_blank(key));
    }
    if !complete {
        return Err(auth_failure("社交平台未配置"));
    }
    if source == Source::Alipay {
        return Err(auth_failure("暂不支持支付宝小程序授权"));
    }
    let config = AuthConfig {
        client_id: client.client_id,
        client_secret: client.client_secret,
        agent_id: client.agent_id,
        redirect_uri,
    };
    let request = AuthRequest::new(&ctx.social_http, source, config)
        .map_err(|error| auth_failure(&error.msg))?;
    Ok((source, request))
}

/// Java `getAuthorizeUrl`：state 为去掉连字符的 UUID。
pub(crate) async fn get_authorize_url(
    ctx: &Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    redirect_uri: String,
) -> Result<String> {
    let (source, request) =
        build_auth_request(ctx, tenant, social_type, user_type, Some(redirect_uri)).await?;
    let state = uuid::Uuid::new_v4().simple().to_string();
    request.authorize(&ctx.redis, &state).await?.ok_or_else(|| {
        // JustAuth 小程序的 `source.authorize()` 抛 `UnsupportedOperationException`，落入系统异常
        Error::internal(format!(
            "{} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code",
            source.name()
        ))
    })
}

/// Java `getAuthUser`：失败时报授权失败（带 JustAuth 的文案）；成功但没有用户标识时报「未获取到用户标识」。
async fn get_auth_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    code: Option<&str>,
    state: Option<&str>,
) -> Result<AuthUser> {
    // 管理端的登录、绑定都不传回调地址（Java 传 null）
    let (_, request) = build_auth_request(ctx, tenant, social_type, user_type, None).await?;
    let response = request.login(&ctx.redis, code, state).await?;
    match &response {
        Ok(_) => tracing::info!(
            social_type,
            state,
            code = 2000,
            "[getAuthUser][请求社交平台]"
        ),
        Err(error) => tracing::info!(
            social_type,
            state,
            code = error.code,
            msg = %error.msg,
            "[getAuthUser][请求社交平台]"
        ),
    }
    let user = response.map_err(|error| auth_failure(&error.msg))?;
    if user.uuid.as_deref().is_none_or(is_blank) {
        return Err(auth_failure("未获取到用户标识"));
    }
    Ok(user)
}

// ========== 社交用户 ==========

fn user_scoped(
    db_backend: sea_orm::DbBackend,
    tenant: &TenantCtx,
) -> sea_orm::Select<social_user::Entity> {
    signed_id_select(
        db_backend,
        social_user::Entity::find()
            .filter(tenant.condition(social_user::Column::TenantId))
            .filter(not_deleted(social_user::Entity)),
    )
}

fn bind_scoped(
    db_backend: sea_orm::DbBackend,
    tenant: &TenantCtx,
) -> sea_orm::Select<social_user_bind::Entity> {
    signed_id_select(
        db_backend,
        social_user_bind::Entity::find()
            .filter(tenant.condition(social_user_bind::Column::TenantId))
            .filter(not_deleted(social_user_bind::Entity)),
    )
}

pub(super) async fn get_social_user<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<social_user::Model>> {
    Ok(user_scoped(db.get_database_backend(), tenant)
        .filter(social_user::Column::Id.eq(id))
        .one(db)
        .await?)
}

/// `SocialUserMapper#selectByTypeAndOpenid`（`selectFirstOne`）。
async fn select_user_by_type_and_openid<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    social_type: i32,
    openid: &str,
) -> Result<Option<social_user::Model>> {
    Ok(user_scoped(db.get_database_backend(), tenant)
        .filter(social_user::Column::Type.eq(social_type))
        .filter(social_user::Column::Openid.eq(openid))
        .order_by_asc(social_user::Column::Id)
        .limit(1)
        .one(db)
        .await?)
}

/// 授权码对应的社交用户：已保存过同一 `type + code + state` 的直接复用，否则需要保存平台返回的用户。
enum Resolved {
    Existing(Box<social_user::Model>),
    Fetched(Box<AuthUser>),
}

/// Java `authSocialUser` 的前半段：查已有记录，没有再向平台换取用户（不在事务里）。
async fn resolve_social_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    code: &str,
    state: &str,
) -> Result<Resolved> {
    let existing = select_one(
        user_scoped(ctx.db.get_database_backend(), tenant)
            .filter(social_user::Column::Type.eq(social_type))
            .filter(social_user::Column::Code.eq(code))
            .filter(social_user::Column::State.eq(state)),
        &ctx.db,
    )
    .await?;
    if let Some(existing) = existing {
        return Ok(Resolved::Existing(Box::new(existing)));
    }
    let user = get_auth_user(ctx, tenant, social_type, user_type, Some(code), Some(state)).await?;
    Ok(Resolved::Fetched(Box::new(user)))
}

/// Java `authSocialUser` 的后半段：按 `type + openid` 更新已有社交用户（为空的字段不更新），否则插入。
async fn save_social_user<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    social_type: i32,
    code: &str,
    state: &str,
    user: AuthUser,
    operator: Option<String>,
) -> Result<social_user::Model> {
    let openid = user.uuid.unwrap_or_default();
    let token = user
        .token
        .access_token
        .clone()
        .map(|token| clip(token, TOKEN_MAX_CHARS));
    let raw_token_info = clip(
        serde_json::to_string(&user.token).map_err(Error::internal)?,
        RAW_INFO_MAX_CHARS,
    );
    let raw_user_info = clip(
        serde_json::to_string(&user.raw_user_info).map_err(Error::internal)?,
        RAW_INFO_MAX_CHARS,
    );
    let nickname = user.nickname.map(|value| clip(value, NICKNAME_MAX_CHARS));
    let avatar = user.avatar.map(|value| clip(value, AVATAR_MAX_CHARS));
    let now = yudao_framework::time::now();
    let id = match select_user_by_type_and_openid(db, tenant, social_type, &openid).await? {
        Some(existing) => {
            use social_user::Column;
            let mut update = social_user::Entity::update_many()
                .col_expr(Column::Type, Expr::value(social_type as i16))
                .col_expr(Column::Code, Expr::value(code))
                .col_expr(Column::State, Expr::value(state))
                .col_expr(Column::Openid, Expr::value(openid))
                .col_expr(Column::RawTokenInfo, Expr::value(raw_token_info))
                .col_expr(Column::RawUserInfo, Expr::value(raw_user_info))
                .col_expr(Column::UpdateTime, Expr::value(now));
            if let Some(token) = token {
                update = update.col_expr(Column::Token, Expr::value(token));
            }
            if let Some(nickname) = nickname {
                update = update.col_expr(Column::Nickname, Expr::value(nickname));
            }
            if let Some(avatar) = avatar {
                update = update.col_expr(Column::Avatar, Expr::value(avatar));
            }
            if let Some(operator) = operator {
                update = update.col_expr(Column::Updater, Expr::value(operator));
            }
            update
                .filter(Column::Id.eq(existing.id))
                .filter(tenant.condition(Column::TenantId))
                .exec(db)
                .await?;
            existing.id
        }
        None => {
            let model = social_user::ActiveModel {
                r#type: Set(social_type as i16),
                openid: Set(openid),
                token: Set(token),
                raw_token_info: Set(raw_token_info),
                nickname: Set(nickname.unwrap_or_default()),
                avatar: Set(avatar),
                raw_user_info: Set(raw_user_info),
                code: Set(code.to_string()),
                state: Set(Some(state.to_string())),
                creator: operator.clone().map_or(NotSet, |value| Set(Some(value))),
                updater: operator.map_or(NotSet, |value| Set(Some(value))),
                create_time: Set(now),
                update_time: Set(now),
                tenant_id: Set(tenant.insert_id()?),
                ..Default::default()
            };
            social_user::Entity::insert(model)
                .exec(db)
                .await?
                .last_insert_id
        }
    };
    get_social_user(db, tenant, id)
        .await?
        .ok_or_else(|| Error::internal("社交用户不能为空"))
}

/// 管理端社交用户与其绑定的用户编号，对应 Java `SocialUserRespDTO`。
pub(crate) struct SocialUserWithBind {
    pub user_id: Option<i64>,
}

/// Java `getSocialUserByCode`：换取（或复用）社交用户并保存，再查绑定的用户。不在事务里，与 Java 一致。
pub(crate) async fn get_social_user_by_code(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_type: i16,
    social_type: i32,
    code: &str,
    state: &str,
) -> Result<SocialUserWithBind> {
    let social_user =
        match resolve_social_user(ctx, tenant, social_type, user_type, code, state).await? {
            Resolved::Existing(model) => *model,
            Resolved::Fetched(user) => {
                save_social_user(&ctx.db, tenant, social_type, code, state, *user, None).await?
            }
        };
    let bind = select_one(
        bind_scoped(ctx.db.get_database_backend(), tenant)
            .filter(social_user_bind::Column::UserType.eq(user_type))
            .filter(social_user_bind::Column::SocialUserId.eq(social_user.id)),
        &ctx.db,
    )
    .await?;
    Ok(SocialUserWithBind {
        user_id: bind.map(|bind| bind.user_id),
    })
}

/// Java `bindSocialUser`：换取社交用户后，在一个事务里保存社交用户、删除该社交用户已有的绑定与该用户在同一平台的
/// 绑定，再插入新绑定。返回 openid。
#[allow(clippy::too_many_arguments)]
pub(crate) async fn bind_social_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_id: i64,
    user_type: i16,
    social_type: i32,
    code: &str,
    state: &str,
    operator: Option<String>,
) -> Result<String> {
    let resolved = resolve_social_user(ctx, tenant, social_type, user_type, code, state).await?;
    let txn = ctx.db.begin().await?;
    let social_user = match resolved {
        Resolved::Existing(model) => *model,
        Resolved::Fetched(user) => {
            save_social_user(
                &txn,
                tenant,
                social_type,
                code,
                state,
                *user,
                operator.clone(),
            )
            .await?
        }
    };
    use social_user_bind::Column;
    mark_deleted(social_user_bind::Entity::update_many())
        .filter(tenant.condition(Column::TenantId))
        .filter(Column::UserType.eq(user_type))
        .filter(Column::SocialUserId.eq(social_user.id))
        .exec(&txn)
        .await?;
    delete_binds_by_user_and_type(&txn, tenant, user_type, user_id, social_user.r#type).await?;
    let now = yudao_framework::time::now();
    let bind = social_user_bind::ActiveModel {
        user_id: Set(user_id),
        user_type: Set(user_type),
        social_type: Set(social_user.r#type),
        social_user_id: Set(social_user.id),
        creator: operator.clone().map_or(NotSet, |value| Set(Some(value))),
        updater: operator.map_or(NotSet, |value| Set(Some(value))),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    social_user_bind::Entity::insert(bind).exec(&txn).await?;
    txn.commit().await?;
    Ok(social_user.openid)
}

/// `SocialUserBindMapper#deleteByUserTypeAndUserIdAndSocialType`。
async fn delete_binds_by_user_and_type<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_type: i16,
    user_id: i64,
    social_type: i16,
) -> Result<()> {
    use social_user_bind::Column;
    mark_deleted(social_user_bind::Entity::update_many())
        .filter(tenant.condition(Column::TenantId))
        .filter(Column::UserType.eq(user_type))
        .filter(Column::UserId.eq(user_id))
        .filter(Column::SocialType.eq(social_type))
        .exec(db)
        .await?;
    Ok(())
}

/// Java `unbindSocialUser`：类型或 openid 为空时找不到社交用户（Java 的 `= NULL` 条件）。
pub(super) async fn unbind_social_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_id: i64,
    user_type: i16,
    social_type: Option<i32>,
    openid: Option<String>,
) -> Result<()> {
    let social_user = match (social_type, openid) {
        (Some(social_type), Some(openid)) => {
            select_user_by_type_and_openid(&ctx.db, tenant, social_type, &openid).await?
        }
        _ => None,
    };
    let Some(social_user) = social_user else {
        return Err(Error::service(SOCIAL_USER_NOT_FOUND));
    };
    delete_binds_by_user_and_type(&ctx.db, tenant, user_type, user_id, social_user.r#type).await
}

/// Java `getSocialUserList`：用户的绑定 → 社交用户（按编号升序）。
pub(super) async fn get_social_user_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    user_type: i16,
) -> Result<Vec<social_user::Model>> {
    let binds = bind_scoped(db.get_database_backend(), tenant)
        .filter(social_user_bind::Column::UserId.eq(user_id))
        .filter(social_user_bind::Column::UserType.eq(user_type))
        .all(db)
        .await?;
    if binds.is_empty() {
        return Ok(Vec::new());
    }
    Ok(user_scoped(db.get_database_backend(), tenant)
        .filter(social_user::Column::Id.is_in(binds.iter().map(|bind| bind.social_user_id)))
        .order_by_asc(social_user::Column::Id)
        .all(db)
        .await?)
}

pub(super) struct SocialUserPageQuery {
    pub r#type: Option<i32>,
    pub nickname: Option<String>,
    pub openid: Option<String>,
    pub create_time: [Option<chrono::NaiveDateTime>; 2],
}

/// `type =`、`nickname LIKE`、`openid LIKE`、`createTime BETWEEN`，`ORDER BY id DESC`。
pub(super) async fn get_social_user_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    query: SocialUserPageQuery,
) -> Result<PageResult<social_user::Model>> {
    use social_user::Column;
    let mut select = user_scoped(db.get_database_backend(), tenant);
    if let Some(value) = query.r#type {
        select = select.filter(Column::Type.eq(value));
    }
    if let Some(value) = query.nickname.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Nickname.contains(value));
    }
    if let Some(value) = query.openid.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Openid.contains(value));
    }
    select = match query.create_time {
        [Some(begin), Some(end)] => select.filter(Column::CreateTime.between(begin, end)),
        [Some(begin), None] => select.filter(Column::CreateTime.gte(begin)),
        [None, Some(end)] => select.filter(Column::CreateTime.lte(end)),
        [None, None] => select,
    };
    paginate(select.order_by_desc(Column::Id), db, page).await
}

#[cfg(test)]
mod tests {
    use super::clip;

    #[test]
    fn clip_counts_chars() {
        assert_eq!(clip("芋道源码".to_string(), 2), "芋道");
        assert_eq!(clip("ab".to_string(), 2), "ab");
    }
}
