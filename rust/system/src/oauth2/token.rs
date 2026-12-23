//! 访问令牌与刷新令牌，对应 Java `OAuth2TokenServiceImpl`、`OAuth2AccessTokenMapper`、
//! `OAuth2RefreshTokenMapper`、`OAuth2AccessTokenRedisDAO`。
//!
//! 与 Java 的差异：令牌校验以数据库为准（每次查库），Redis 里的 `oauth2_access_token:{token}`
//! 只按 Java 格式写入和删除，供同库运行的 Java 实例读取；吊销（软删）提交后立即生效。
//!
//! # 租户语义
//!
//! - 全局识别：按令牌值查找不带租户条件，对应 Java `OAuth2AccessTokenMapper#selectByAccessToken`、
//!   `OAuth2RefreshTokenMapper#selectByRefreshToken` 的 `@TenantIgnore`（文件上传、WebSocket 等场景可能不带
//!   `tenant-id`）。识别出的令牌归属由安全守卫与请求租户比对（不一致返回 403）。
//! - 刷新、退出、过期清理是对令牌的业务操作，只在令牌所属租户与请求租户一致时进行，写入与删除都带令牌
//!   所属租户的条件。不一致时刷新返回「无效的刷新令牌」、退出什么都不做（不删缓存、不记日志）。
//! - 签发（登录、刷新）与吊销（禁用、删除用户）按用户行串行：签发在事务里对用户行加共享锁并复核状态，
//!   见 [`crate::user::repo::lock_for_token`]。
//! - 锁序统一为“用户行 → 刷新令牌行 → 访问令牌”：刷新签发锁刷新令牌行后插入访问令牌；退出与过期清理
//!   先锁刷新令牌行，再加锁读取并删除该组访问令牌，所以退出完成后不会留下并发刷新签发的访问令牌。
//! - 提交后的 Redis 写入、删除是可恢复的副作用：失败只记日志，不把已提交的结果报成失败。

use std::collections::BTreeMap;

use chrono::NaiveDateTime;
use redis::AsyncCommands;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityName, EntityTrait, QueryFilter,
    QueryOrder, QuerySelect, TransactionTrait,
};
use serde::Serialize;
use yudao_framework::common::enums::{common_status, user_type};
use yudao_framework::common::exception::global;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::{JsonDateTime, now};
use yudao_framework::db::{SequenceTables, mark_deleted, mark_deleted_by, not_deleted};
use yudao_framework::security::LoginUser;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::client::{has_text, valid_client};
use crate::Ctx;
use crate::entity::{
    oauth2_access_token as access, oauth2_code as code, oauth2_refresh_token as refresh,
};
use crate::enums::error_code::AUTH_LOGIN_USER_DISABLED;
use crate::user;

const REDIS_KEY_PREFIX: &str = "oauth2_access_token:";

fn redis_key(token: &str) -> String {
    format!("{REDIS_KEY_PREFIX}{token}")
}

/// `IdUtil.fastSimpleUUID()`：随机 UUID 去掉横线，32 位小写十六进制。
fn generate_token() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}

fn is_expired(time: NaiveDateTime) -> bool {
    now() > time
}

/// Java `buildUserInfo`：管理员为 `{nickname, deptId}`，其它为空。
async fn build_user_info<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    kind: i16,
) -> Result<String> {
    let mut info: BTreeMap<&str, Option<String>> = BTreeMap::new();
    if user_id > 0 && kind == user_type::ADMIN {
        let user = user::repo::select_by_id(db, tenant, user_id)
            .await?
            .ok_or_else(|| Error::internal(format!("构建令牌用户信息时用户 {user_id} 不存在")))?;
        info.insert("nickname", Some(user.nickname));
        info.insert("deptId", user.dept_id.map(|id| id.to_string()));
    }
    serde_json::to_string(&info).map_err(Error::internal)
}

/// 写入 Redis 的结构，对应 Java `JsonUtils.toJsonString(OAuth2AccessTokenDO)`（审计字段置空）。
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct RedisAccessToken<'a> {
    id: JsonLong,
    access_token: &'a str,
    refresh_token: &'a str,
    user_id: JsonLong,
    user_type: i16,
    user_info: serde_json::Value,
    client_id: &'a str,
    scopes: Option<serde_json::Value>,
    expires_time: JsonDateTime,
    tenant_id: JsonLong,
    create_time: Option<()>,
    update_time: Option<()>,
    creator: Option<()>,
    updater: Option<()>,
    deleted: Option<()>,
}

/// 全局识别令牌时的租户作用域，依据见模块文档。
const GLOBAL_LOOKUP: TenantCtx = TenantCtx::Ignore(
    "按令牌值全局识别：Java selectByAccessToken/selectByRefreshToken 标注 @TenantIgnore",
);

const INVALID_REFRESH_TOKEN: &str = "无效的刷新令牌";

/// 写 Redis 缓存。数据库已提交，失败只记日志（Rust 侧校验以数据库为准，缓存只供同库的 Java 实例读取）。
///
/// 写入后再按数据库复核一次：提交与写缓存之间令牌可能已被并发的退出、吊销删掉（它们提交后才清缓存），
/// 此时删掉刚写入的缓存，避免同组会话在缓存里复活。复核在写入之后，晚于复核提交的吊销自己会清缓存。
/// 复核按令牌所属租户显式过滤；复核本身失败时同样删掉刚写入的缓存（鉴权仍以数据库为准，只损失缓存），
/// 删除失败只记日志。
async fn redis_set(ctx: &Ctx, token: &access::Model) {
    if let Err(error) = try_redis_set(ctx, token).await {
        tracing::warn!(%error, user_id = token.user_id, "写入访问令牌缓存失败，令牌已生效");
        return;
    }
    let alive = access::Entity::find_by_id(token.id)
        .filter(access::Column::TenantId.eq(token.tenant_id))
        .filter(not_deleted(access::Entity))
        .one(&ctx.db)
        .await;
    match alive {
        Ok(Some(_)) => {}
        Ok(None) => redis_delete(ctx, std::slice::from_ref(&token.access_token)).await,
        Err(error) => {
            tracing::warn!(%error, user_id = token.user_id, "复核访问令牌失败，删除刚写入的缓存");
            redis_delete(ctx, std::slice::from_ref(&token.access_token)).await;
        }
    }
}

async fn try_redis_set(ctx: &Ctx, token: &access::Model) -> Result<()> {
    let ttl = (token.expires_time - now()).num_seconds();
    if ttl <= 0 {
        return Ok(());
    }
    let value = RedisAccessToken {
        id: JsonLong(token.id),
        access_token: &token.access_token,
        refresh_token: &token.refresh_token,
        user_id: JsonLong(token.user_id),
        user_type: token.user_type,
        user_info: serde_json::from_str(&token.user_info).unwrap_or(serde_json::Value::Null),
        client_id: &token.client_id,
        scopes: token
            .scopes
            .as_deref()
            .and_then(|scopes| serde_json::from_str(scopes).ok()),
        expires_time: JsonDateTime(token.expires_time),
        tenant_id: JsonLong(token.tenant_id),
        create_time: None,
        update_time: None,
        creator: None,
        updater: None,
        deleted: None,
    };
    let json = serde_json::to_string(&value).map_err(Error::internal)?;
    let mut redis = ctx.redis.clone();
    let _: () = redis
        .set_ex(redis_key(&token.access_token), json, ttl as u64)
        .await?;
    Ok(())
}

/// 删除 Redis 缓存。数据库已提交，失败时重试一次（同 Java `removeAdminUserTokens`；连接断开后的第一条命令
/// 总会失败，同时触发重连），仍失败只记日志（Rust 侧校验以数据库为准，缓存只供同库的 Java 实例读取）。
async fn redis_delete(ctx: &Ctx, tokens: &[String]) {
    if tokens.is_empty() {
        return;
    }
    let keys: Vec<String> = tokens.iter().map(|token| redis_key(token)).collect();
    let mut redis = ctx.redis.clone();
    let Err(error) = redis.del::<_, ()>(&keys).await else {
        return;
    };
    tracing::warn!(%error, count = keys.len(), "清理访问令牌缓存失败，重试一次");
    if let Err(error) = redis.del::<_, ()>(&keys).await {
        tracing::error!(%error, count = keys.len(), "清理访问令牌缓存失败");
    }
}

/// 签发前在事务里锁住用户行并复核状态（只对管理员；其它用户类型不在本服务范围）。
/// 用户已删除或停用时返回 `false`。
async fn lock_active_user<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    kind: i16,
) -> Result<bool> {
    if kind != user_type::ADMIN {
        return Ok(true);
    }
    Ok(user::repo::lock_for_token(db, tenant, user_id)
        .await?
        .is_some_and(|user| user.status == common_status::ENABLE))
}

/// 刷新令牌与访问令牌在 PostgreSQL 下共用的主键序列：Java 9be291b8 的 `OAuth2RefreshTokenDO` 与
/// `OAuth2AccessTokenDO` 都写 `@KeySequence("system_oauth2_access_token_seq")`，同库与 Java 交替运行时
/// 两边给刷新令牌取的主键来自同一序列，不会撞上对方已写的行。`system_oauth2_refresh_token_seq` 不用。
///
/// 早先 Rust 按表名从 `system_oauth2_refresh_token_seq` 给刷新令牌取主键；这类库的刷新令牌主键可能已越过
/// 共用序列，启动时由 [`required_sequences`] 只读检查，落后时拒绝启动，停掉写入方后执行一次
/// `rust/deploy/postgresql-after-import.sql`（rust/DIFF.md）。
pub(crate) const TOKEN_SEQUENCE: &str = "system_oauth2_access_token_seq";

/// 从 [`TOKEN_SEQUENCE`] 取主键的表，供 server 启动时只读检查序列已越过各表已用的主键。
pub(crate) fn required_sequences() -> Vec<SequenceTables> {
    vec![SequenceTables {
        sequence: TOKEN_SEQUENCE,
        columns: vec![
            (access::Entity.table_name(), "id"),
            (refresh::Entity.table_name(), "id"),
        ],
        warn_only: false,
    }]
}

/// Java `createAccessToken`：同一事务内先插入刷新令牌再插入访问令牌，提交后写 Redis。
///
/// 事务内锁住用户行复核状态，与并发的禁用、删除串行；此时用户已被禁用则返回「用户已被禁用」。
pub(crate) async fn create_access_token(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_id: i64,
    kind: i16,
    client_id: &str,
    operator: Option<&str>,
) -> Result<access::Model> {
    let client = valid_client(&ctx.db, client_id).await?;
    let txn = ctx.db.begin().await?;
    if !lock_active_user(&txn, tenant, user_id, kind).await? {
        return Err(Error::service(AUTH_LOGIN_USER_DISABLED));
    }
    let created = now();
    let refresh_model = refresh::ActiveModel {
        user_id: Set(user_id),
        refresh_token: Set(generate_token()),
        user_type: Set(kind),
        client_id: Set(client.client_id.clone()),
        expires_time: Set(
            created + chrono::Duration::seconds(client.refresh_token_validity_seconds.into())
        ),
        creator: Set(operator.map(str::to_owned)),
        updater: Set(operator.map(str::to_owned)),
        create_time: Set(created),
        update_time: Set(created),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    let refresh_token =
        yudao_framework::db::insert_with_sequence(&txn, refresh_model, TOKEN_SEQUENCE)
            .await?
            .exec_with_returning(&txn)
            .await?;
    let token = insert_access_token(&txn, &refresh_token, &client, operator).await?;
    txn.commit().await?;
    redis_set(ctx, &token).await;
    Ok(token)
}

async fn insert_access_token<C: ConnectionTrait>(
    db: &C,
    refresh_token: &refresh::Model,
    client: &crate::entity::oauth2_client::Model,
    operator: Option<&str>,
) -> Result<access::Model> {
    let created = now();
    let user_info = build_user_info(
        db,
        &TenantCtx::Tenant(refresh_token.tenant_id),
        refresh_token.user_id,
        refresh_token.user_type,
    )
    .await?;
    let model = access::ActiveModel {
        user_id: Set(refresh_token.user_id),
        user_type: Set(refresh_token.user_type),
        user_info: Set(user_info),
        access_token: Set(generate_token()),
        refresh_token: Set(refresh_token.refresh_token.clone()),
        client_id: Set(client.client_id.clone()),
        scopes: Set(refresh_token.scopes.clone()),
        expires_time: Set(
            created + chrono::Duration::seconds(client.access_token_validity_seconds.into())
        ),
        creator: Set(operator.map(str::to_owned)),
        updater: Set(operator.map(str::to_owned)),
        create_time: Set(created),
        update_time: Set(created),
        tenant_id: Set(refresh_token.tenant_id),
        ..Default::default()
    };
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?)
}

/// 按刷新令牌值查找（全局识别或租户内）；`lock` 时加排他锁。
async fn select_refresh_token<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    token: &str,
    lock: bool,
) -> Result<Option<refresh::Model>> {
    let mut select = refresh::Entity::find()
        .filter(refresh::Column::RefreshToken.eq(token))
        .filter(tenant.condition(refresh::Column::TenantId))
        .filter(not_deleted(refresh::Entity));
    if lock {
        select = select.lock_exclusive();
    }
    Ok(select.one(db).await?)
}

/// 按访问令牌值查找（全局识别）。
async fn select_access_token<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    token: &str,
) -> Result<Option<access::Model>> {
    Ok(access::Entity::find()
        .filter(access::Column::AccessToken.eq(token))
        .filter(tenant.condition(access::Column::TenantId))
        .filter(not_deleted(access::Entity))
        .one(db)
        .await?)
}

/// 令牌所属租户与请求租户一致时，返回令牌所属租户的作用域。
fn owned_scope(request: &TenantCtx, token_tenant: i64) -> Option<TenantCtx> {
    (request.id() == Some(token_tenant)).then_some(TenantCtx::Tenant(token_tenant))
}

/// 删除同一刷新令牌下的访问令牌（租户内），返回实际被本次删除的访问令牌值，供提交后清理 Redis。
///
/// 锁序与签发、吊销一致（刷新令牌 → 访问令牌）：先锁住刷新令牌行，等并发的刷新签发提交，并挡住
/// 之后的签发；再用加锁读取（当前读）取该组访问令牌，能看到刚提交的令牌。
///
/// 逐行按 Java `oauth2AccessTokenMapper.deleteById` 逻辑删除：MyBatis-Plus 3.5.18.1 的 `deleteById` 带更新填充，
/// 同时写 `update_time` 与 `updater`（当前登录用户，没有时写 NULL，填充字段不按 null 跳过）。
async fn remove_access_tokens_by_refresh_token<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    refresh_token: &str,
    current: Option<&access::Model>,
    operator: Option<&str>,
) -> Result<Vec<String>> {
    select_refresh_token(db, tenant, refresh_token, true).await?;
    let mut tokens = access::Entity::find()
        .filter(access::Column::RefreshToken.eq(refresh_token))
        .filter(tenant.condition(access::Column::TenantId))
        .filter(not_deleted(access::Entity))
        .order_by_asc(access::Column::Id)
        .lock_exclusive()
        .all(db)
        .await?;
    if let Some(current) = current
        && !tokens.iter().any(|token| token.id == current.id)
    {
        tokens.push(current.clone());
        tokens.sort_by_key(|token| token.id);
    }
    let mut removed = Vec::new();
    let deleted_at = now();
    for token in tokens {
        let rows = mark_deleted(access::Entity::update_many())
            .col_expr(access::Column::UpdateTime, Expr::value(deleted_at))
            .col_expr(
                access::Column::Updater,
                Expr::value(operator.map(str::to_owned)),
            )
            .filter(access::Column::Id.eq(token.id))
            .filter(tenant.condition(access::Column::TenantId))
            .filter(not_deleted(access::Entity))
            .exec(db)
            .await?
            .rows_affected;
        if rows > 0 {
            removed.push(token.access_token);
        }
    }
    Ok(removed)
}

/// 软删刷新令牌（租户内），返回是否由本次删除。
///
/// Java `deleteByRefreshToken` 是按条件的 `delete(wrapper)`：MyBatis-Plus 3.5.18.1 的条件逻辑删除只写
/// `deleted = 1`，不做更新填充，所以这里不改 `update_time`、`updater`。
async fn remove_refresh_token<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    refresh_token: &str,
) -> Result<bool> {
    Ok(mark_deleted(refresh::Entity::update_many())
        .filter(refresh::Column::RefreshToken.eq(refresh_token))
        .filter(tenant.condition(refresh::Column::TenantId))
        .filter(not_deleted(refresh::Entity))
        .exec(db)
        .await?
        .rows_affected
        > 0)
}

/// Java `refreshAccessToken`：不轮换刷新令牌、不删旧访问令牌；过期时删除并返回 401。
///
/// 只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE，返回系统异常；这里统一返回
/// 「无效的刷新令牌」，见 rust/DIFF.md）。签发在事务里锁住刷新令牌与用户行：刷新令牌已被
/// 吊销、用户已停用或删除时同样返回「无效的刷新令牌」（Java 停用用户时已删除其令牌，响应相同）。
pub(crate) async fn refresh_access_token(
    ctx: &Ctx,
    tenant: &TenantCtx,
    token: &str,
    client_id: &str,
    operator: Option<&str>,
) -> Result<access::Model> {
    let invalid = || Error::of(global::BAD_REQUEST.code, INVALID_REFRESH_TOKEN);
    let refresh_token = select_refresh_token(&ctx.db, &GLOBAL_LOOKUP, token, false)
        .await?
        .ok_or_else(invalid)?;
    let Some(owned) = owned_scope(tenant, refresh_token.tenant_id) else {
        tracing::warn!(
            token_tenant = refresh_token.tenant_id,
            request_tenant = ?tenant.id(),
            "刷新令牌不属于请求租户"
        );
        return Err(invalid());
    };
    let client = valid_client(&ctx.db, client_id).await?;
    if client_id != refresh_token.client_id {
        return Err(Error::of(
            global::BAD_REQUEST.code,
            "刷新令牌的客户端编号不正确",
        ));
    }
    if is_expired(refresh_token.expires_time) {
        let txn = ctx.db.begin().await?;
        // 访问令牌逐个 deleteById、刷新令牌 deleteById：都按更新填充写 update_time 与 updater
        // （请求带有效访问令牌时为该登录用户，匿名刷新为 NULL）
        let mut removed =
            remove_access_tokens_by_refresh_token(&txn, &owned, token, None, operator).await?;
        let rows = mark_deleted_by(refresh::Entity::update_many(), operator.map(str::to_owned))
            .filter(refresh::Column::Id.eq(refresh_token.id))
            .filter(owned.condition(refresh::Column::TenantId))
            .exec(&txn)
            .await?
            .rows_affected;
        if rows > 0 {
            removed.push(token.to_owned());
        }
        txn.commit().await?;
        redis_delete(ctx, &removed).await;
        return Err(Error::of(global::UNAUTHORIZED.code, "刷新令牌已过期"));
    }
    let txn = ctx.db.begin().await?;
    // 锁顺序与吊销一致：先用户行，再刷新令牌
    if !lock_active_user(&txn, &owned, refresh_token.user_id, refresh_token.user_type).await? {
        return Err(invalid());
    }
    let refresh_token = select_refresh_token(&txn, &owned, token, true)
        .await?
        .ok_or_else(invalid)?;
    let created = insert_access_token(&txn, &refresh_token, &client, operator).await?;
    txn.commit().await?;
    redis_set(ctx, &created).await;
    Ok(created)
}

/// Java `checkAccessToken`：令牌不存在或过期时返回 401 业务错误。
///
/// 全局识别（见模块文档）；按 Java `getAccessToken`，令牌查不到时再按刷新令牌查（WebSocket 等只能带
/// 一个令牌的场景）。令牌归属由安全守卫与请求租户比对。
pub(crate) async fn check_access_token(ctx: &Ctx, token: &str) -> Result<LoginUser> {
    let found = match select_access_token(&ctx.db, &GLOBAL_LOOKUP, token).await? {
        Some(found) => Some(found),
        None => match select_refresh_token(&ctx.db, &GLOBAL_LOOKUP, token, false).await? {
            Some(refresh_token) if !is_expired(refresh_token.expires_time) => {
                let user_info = build_user_info(
                    &ctx.db,
                    &TenantCtx::Tenant(refresh_token.tenant_id),
                    refresh_token.user_id,
                    refresh_token.user_type,
                )
                .await?;
                Some(access::Model {
                    id: refresh_token.id,
                    user_id: refresh_token.user_id,
                    user_type: refresh_token.user_type,
                    user_info,
                    access_token: refresh_token.refresh_token.clone(),
                    refresh_token: refresh_token.refresh_token,
                    client_id: refresh_token.client_id,
                    scopes: refresh_token.scopes,
                    expires_time: refresh_token.expires_time,
                    creator: None,
                    create_time: refresh_token.create_time,
                    updater: None,
                    update_time: refresh_token.update_time,
                    tenant_id: refresh_token.tenant_id,
                })
            }
            _ => None,
        },
    };
    let token = found.ok_or_else(|| Error::of(global::UNAUTHORIZED.code, "访问令牌不存在"))?;
    if is_expired(token.expires_time) {
        return Err(Error::of(global::UNAUTHORIZED.code, "访问令牌已过期"));
    }
    let info: BTreeMap<String, Option<String>> =
        serde_json::from_str(&token.user_info).unwrap_or_default();
    let scopes: Vec<String> = token
        .scopes
        .as_deref()
        .and_then(|scopes| serde_json::from_str(scopes).ok())
        .unwrap_or_default();
    Ok(LoginUser {
        id: token.user_id,
        user_type: token.user_type,
        tenant_id: token.tenant_id,
        scopes,
        expires_time: token.expires_time,
        info: info
            .into_iter()
            .filter_map(|(key, value)| value.map(|value| (key, value)))
            .collect(),
        visit_tenant_id: None,
    })
}

/// Java `removeAccessToken(accessToken)`：删除同一刷新令牌下的全部访问令牌和刷新令牌。
///
/// 只处理属于请求租户的令牌（`tenant` 是请求租户）。令牌不存在、不属于请求租户，或已被并发的退出、
/// 吊销删掉（本次没有删除任何行）时返回 `None`，调用方不记登出日志、也不清缓存。
///
/// `operator` 是当前登录用户编号，写入被删除访问令牌行的 `updater`（自己登出是本人，强制退出是管理员）。
pub(crate) async fn remove_access_token(
    ctx: &Ctx,
    tenant: &TenantCtx,
    token: &str,
    operator: Option<&str>,
) -> Result<Option<access::Model>> {
    let Some(found) = select_access_token(&ctx.db, &GLOBAL_LOOKUP, token).await? else {
        return Ok(None);
    };
    let Some(owned) = owned_scope(tenant, found.tenant_id) else {
        tracing::warn!(
            token_tenant = found.tenant_id,
            request_tenant = ?tenant.id(),
            "退出的令牌不属于请求租户，忽略"
        );
        return Ok(None);
    };
    let txn = ctx.db.begin().await?;
    let mut removed = remove_access_tokens_by_refresh_token(
        &txn,
        &owned,
        &found.refresh_token,
        Some(&found),
        operator,
    )
    .await?;
    let refresh_removed = remove_refresh_token(&txn, &owned, &found.refresh_token).await?;
    if removed.is_empty() && !refresh_removed {
        txn.rollback().await?;
        return Ok(None);
    }
    txn.commit().await?;
    removed.push(found.refresh_token.clone());
    redis_delete(ctx, &removed).await;
    Ok(Some(found))
}

/// Java `getAccessTokenPage`（`OAuth2AccessTokenMapper#selectPage`）：请求租户内未过期的访问令牌，
/// `user_id =`、`user_type =`、`client_id LIKE`（有非空白字符时），`ORDER BY id DESC`。
pub(crate) async fn get_access_token_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    user_id: Option<i64>,
    kind: Option<i32>,
    client_id: Option<&str>,
) -> Result<PageResult<access::Model>> {
    let mut select = access::Entity::find()
        .filter(tenant.condition(access::Column::TenantId))
        .filter(not_deleted(access::Entity))
        .filter(access::Column::ExpiresTime.gt(now()));
    if let Some(user_id) = user_id {
        select = select.filter(access::Column::UserId.eq(user_id));
    }
    if let Some(kind) = kind {
        select = select.filter(access::Column::UserType.eq(kind));
    }
    if let Some(client_id) = client_id.filter(|value| has_text(value)) {
        select = select.filter(access::Column::ClientId.contains(client_id));
    }
    paginate(select.order_by_desc(access::Column::Id), db, page).await
}

/// Java `removeAdminUserTokens`：在调用方事务内软删用户的全部令牌，返回提交后要清理的 Redis 令牌。
///
/// 调用方已在同一事务里更新了用户行（禁用、删除），与签发方的用户行共享锁串行；这里再用加锁读取，
/// 确保能看到签发方刚提交的令牌。
///
/// 按 Java 先查授权码、刷新令牌、访问令牌，再按主键删除授权码（`deleteByIds`）、访问令牌（逐个 `deleteById`）、
/// 刷新令牌（`deleteByIds`）：都带更新填充，`updater` 为操作的管理员（`operator`）。
pub(crate) async fn remove_user_tokens<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_ids: &[i64],
    kind: i16,
    operator: Option<String>,
) -> Result<Vec<String>> {
    if user_ids.is_empty() {
        return Ok(Vec::new());
    }
    let code_ids: Vec<i64> = code::Entity::find()
        .select_only()
        .column(code::Column::Id)
        .filter(code::Column::UserId.is_in(user_ids.iter().copied()))
        .filter(code::Column::UserType.eq(kind))
        .filter(tenant.condition(code::Column::TenantId))
        .filter(not_deleted(code::Entity))
        .into_tuple()
        .all(db)
        .await?;
    let refresh_tokens = refresh::Entity::find()
        .filter(refresh::Column::UserId.is_in(user_ids.iter().copied()))
        .filter(refresh::Column::UserType.eq(kind))
        .filter(tenant.condition(refresh::Column::TenantId))
        .filter(not_deleted(refresh::Entity))
        .lock_exclusive()
        .all(db)
        .await?;
    let tokens = access::Entity::find()
        .filter(access::Column::UserId.is_in(user_ids.iter().copied()))
        .filter(access::Column::UserType.eq(kind))
        .filter(tenant.condition(access::Column::TenantId))
        .filter(not_deleted(access::Entity))
        .lock_exclusive()
        .all(db)
        .await?;
    if !code_ids.is_empty() {
        mark_deleted_by(code::Entity::update_many(), operator.clone())
            .filter(code::Column::Id.is_in(code_ids))
            .filter(tenant.condition(code::Column::TenantId))
            .exec(db)
            .await?;
    }
    let mut access_ids: Vec<i64> = tokens.iter().map(|token| token.id).collect();
    access_ids.sort_unstable();
    if !access_ids.is_empty() {
        mark_deleted_by(access::Entity::update_many(), operator.clone())
            .filter(access::Column::Id.is_in(access_ids))
            .filter(tenant.condition(access::Column::TenantId))
            .exec(db)
            .await?;
    }
    if !refresh_tokens.is_empty() {
        mark_deleted_by(refresh::Entity::update_many(), operator)
            .filter(refresh::Column::Id.is_in(refresh_tokens.iter().map(|token| token.id)))
            .filter(tenant.condition(refresh::Column::TenantId))
            .exec(db)
            .await?;
    }
    let mut keys: Vec<String> = Vec::new();
    for token in &tokens {
        keys.push(token.access_token.clone());
        keys.push(token.refresh_token.clone());
    }
    keys.extend(refresh_tokens.into_iter().map(|token| token.refresh_token));
    keys.sort();
    keys.dedup();
    Ok(keys)
}

/// 提交后清理 `remove_user_tokens` 返回的缓存。
pub(crate) async fn clear_cached_tokens(ctx: &Ctx, tokens: &[String]) {
    redis_delete(ctx, tokens).await;
}
