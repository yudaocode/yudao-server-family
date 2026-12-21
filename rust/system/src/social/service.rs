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
//! - 社交用户的昵称、头像超过列宽时按字符截断，原始数据超过列宽时存 `{"truncated":true}`（Java 写库失败）；
//!   昵称为空时插入空串（Java 因列非空写库失败）；
//! - 不保存、不返回可复用的授权材料：`token` 为空、`code` 为空串、`state` 为空，原始数据去掉令牌等凭据字段；
//!   不按 `type + code + state` 复用历史社交用户，未绑定的社交登录改用一次性接续记录，见 [`get_social_user_by_code`]；
//! - 绑定在事务里先锁定被绑定的用户，同一用户的并发绑定依次执行。

use ::redis::AsyncCommands;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter,
    QueryOrder, QuerySelect, TransactionTrait,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{
    mark_deleted, mark_deleted_by, not_deleted, select_one, signed_id_select,
};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::dto::SocialClientSaveReqVo;
use super::provider::{AuthConfig, AuthRequest, AuthUser, Source};
use crate::Ctx;
use crate::entity::{social_client, social_user, social_user_bind};
use crate::enums::error_code::{
    SOCIAL_CLIENT_NOT_EXISTS, SOCIAL_CLIENT_UNIQUE, SOCIAL_USER_AUTH_FAILURE,
    SOCIAL_USER_NOT_FOUND, USER_IS_DISABLE, USER_NOT_EXISTS,
};

/// 社交用户各列的最大字符数（`system_social_user`）。
const NICKNAME_MAX_CHARS: usize = 32;
const AVATAR_MAX_CHARS: usize = 255;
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
    let now = yudao_framework::common::util::time::now();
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
    Ok(yudao_framework::db::insert(db, model)
        .await?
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
            Expr::value(yudao_framework::common::util::time::now()),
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
    operator: Option<String>,
) -> Result<()> {
    validate_client_exists(db, tenant, Some(id)).await?;
    delete_social_client_list(db, tenant, &[id], operator).await
}

/// `deleteById`/`deleteByIds`：带更新填充（updater 为删除人，update_time 为应用时钟）。
pub(super) async fn delete_social_client_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
    operator: Option<String>,
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(social_client::Entity::update_many(), operator)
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

/// 启用的社交客户端构造出的授权请求，带客户端编号与凭据指纹（登录接续记录按指纹核对）。
struct BuiltRequest<'a> {
    source: Source,
    client_id: i64,
    client_fingerprint: String,
    request: AuthRequest<'a>,
}

/// 社交客户端的凭据指纹：数据行编号与应用编号、密钥、agentId、公钥的摘要。同一数据行原地换了凭据时随之改变，
/// 只改名称等其它列时不变。只存摘要，不存凭据本身。
fn client_fingerprint(client: &social_client::Model) -> String {
    let mut hasher = Sha256::new();
    for part in [
        client.id.to_string().as_str(),
        client.client_id.as_str(),
        client.client_secret.as_str(),
        client.agent_id.as_deref().unwrap_or_default(),
        client.public_key.as_deref().unwrap_or_default(),
    ] {
        // 长度前缀分隔，各段拼接不产生歧义
        hasher.update((part.len() as u64).to_be_bytes());
        hasher.update(part.as_bytes());
    }
    hex::encode(hasher.finalize())
}

/// Java `buildAuthRequest`：社交平台 → 启用且配置完整的社交客户端 → 构造请求（凭据、回调地址校验失败按授权失败返回）。
async fn build_auth_request<'a>(
    ctx: &'a Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    redirect_uri: Option<String>,
) -> Result<BuiltRequest<'a>> {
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
    let client_id = client.id;
    let fingerprint = client_fingerprint(&client);
    let config = AuthConfig {
        client_id: client.client_id,
        client_secret: client.client_secret,
        agent_id: client.agent_id,
        redirect_uri,
    };
    let request = AuthRequest::new(&ctx.social_http, source, config)
        .map_err(|error| auth_failure(&error.msg))?;
    Ok(BuiltRequest {
        source,
        client_id,
        client_fingerprint: fingerprint,
        request,
    })
}

/// Java `getAuthorizeUrl`：state 为去掉连字符的 UUID。
pub(crate) async fn get_authorize_url(
    ctx: &Ctx,
    tenant: &TenantCtx,
    social_type: i32,
    user_type: i16,
    redirect_uri: String,
) -> Result<String> {
    let built = build_auth_request(ctx, tenant, social_type, user_type, Some(redirect_uri)).await?;
    let state = uuid::Uuid::new_v4().simple().to_string();
    built
        .request
        .authorize(
            &ctx.redis,
            &state,
            &state_binding(tenant, user_type, social_type, built.client_id),
        )
        .await?
        .ok_or_else(|| {
            // JustAuth 小程序的 `source.authorize()` 抛 `UnsupportedOperationException`，落入系统异常
            Error::internal(format!(
                "{} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code",
                built.source.name()
            ))
        })
}

/// 授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。
fn state_binding(tenant: &TenantCtx, user_type: i16, social_type: i32, client_id: i64) -> String {
    format!(
        "{}:{user_type}:{social_type}:{client_id}",
        tenant.id().unwrap_or_default()
    )
}

/// Java `getAuthUser`：失败时报授权失败（带 JustAuth 的文案）；成功但没有用户标识时报「未获取到用户标识」。
/// 运行日志不记 state 与授权码（Java 记录 state）。
async fn get_auth_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_type: i16,
    built: &BuiltRequest<'_>,
    social_type: i32,
    code: Option<&str>,
    state: Option<&str>,
) -> Result<AuthUser> {
    let binding = state_binding(tenant, user_type, social_type, built.client_id);
    let response = built
        .request
        .login(&ctx.redis, code, state, &binding)
        .await?;
    match &response {
        Ok(_) => tracing::info!(social_type, code = 2000, "[getAuthUser][请求社交平台]"),
        Err(error) => tracing::info!(
            social_type,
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

/// 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线）。
const CREDENTIAL_KEYS: [&str; 12] = [
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "accesscode",
    "code",
    "oauthtoken",
    "oauthtokensecret",
    "sessionkey",
    "mackey",
    "userticket",
    "token",
    "secret",
];

fn is_credential_key(key: &str) -> bool {
    let normalized: String = key
        .chars()
        .filter(|c| *c != '_')
        .flat_map(char::to_lowercase)
        .collect();
    CREDENTIAL_KEYS.contains(&normalized.as_str())
}

/// 递归删除凭据字段。
fn scrub_value(value: &mut Value) {
    match value {
        Value::Object(map) => {
            map.retain(|key, _| !is_credential_key(key));
            // 脱敏后的平台 JSON 按字段名稳定存储，日志保留请求键序不影响这里。
            map.sort_keys();
            map.values_mut().for_each(scrub_value);
        }
        Value::Array(items) => items.iter_mut().for_each(scrub_value),
        _ => {}
    }
}

/// 序列化为保存用的 JSON：去掉凭据字段；超过列宽时存 `{"truncated":true}`，不存截断后不合法的半个 JSON。
fn stored_json(mut value: Value) -> Result<String> {
    scrub_value(&mut value);
    Ok(fit_column(
        serde_json::to_string(&value).map_err(Error::internal)?,
    ))
}

fn fit_column(text: String) -> String {
    if text.chars().count() > RAW_INFO_MAX_CHARS {
        r#"{"truncated":true}"#.to_string()
    } else {
        text
    }
}

/// 返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则不返回（库里可能有 Java 写入的完整令牌）。
pub(super) fn scrubbed_json(text: &str) -> Option<String> {
    let mut value: Value = serde_json::from_str(text).ok()?;
    scrub_value(&mut value);
    serde_json::to_string(&value).ok()
}

/// Java `authSocialUser` 的保存部分：按 `type + openid` 更新已有社交用户（为空的字段不更新），否则插入。
///
/// 不保存可复用的授权材料：`token` 为空，`raw_token_info`、`raw_user_info` 去掉凭据字段，`code` 存空串、
/// `state` 为空（Java 原样保存，并据 `type + code + state` 复用社交用户）。
async fn save_social_user<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    social_type: i32,
    user: AuthUser,
    operator: Option<String>,
) -> Result<social_user::Model> {
    let openid = user.uuid.unwrap_or_default();
    // 令牌按 Java 字段顺序序列化，先清空凭据字段
    let mut token = user.token;
    token.access_token = None;
    token.refresh_token = None;
    token.id_token = None;
    token.access_code = None;
    token.code = None;
    token.oauth_token = None;
    token.oauth_token_secret = None;
    token.mac_key = None;
    let raw_token_info = fit_column(serde_json::to_string(&token).map_err(Error::internal)?);
    let raw_user_info = stored_json(user.raw_user_info.unwrap_or(Value::Null))?;
    let nickname = user.nickname.map(|value| clip(value, NICKNAME_MAX_CHARS));
    let avatar = user.avatar.map(|value| clip(value, AVATAR_MAX_CHARS));
    let now = yudao_framework::common::util::time::now();
    let id = match select_user_by_type_and_openid(db, tenant, social_type, &openid).await? {
        Some(existing) => {
            use social_user::Column;
            let mut update = social_user::Entity::update_many()
                .col_expr(Column::Type, Expr::value(social_type as i16))
                .col_expr(Column::Code, Expr::value(""))
                .col_expr(Column::State, Expr::value(Option::<String>::None))
                .col_expr(Column::Token, Expr::value(Option::<String>::None))
                .col_expr(Column::Openid, Expr::value(openid))
                .col_expr(Column::RawTokenInfo, Expr::value(raw_token_info))
                .col_expr(Column::RawUserInfo, Expr::value(raw_user_info))
                .col_expr(Column::UpdateTime, Expr::value(now));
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
                .filter(not_deleted(social_user::Entity))
                .exec(db)
                .await?;
            existing.id
        }
        None => {
            let model = social_user::ActiveModel {
                r#type: Set(social_type as i16),
                openid: Set(openid),
                token: Set(None),
                raw_token_info: Set(raw_token_info),
                nickname: Set(nickname.unwrap_or_default()),
                avatar: Set(avatar),
                raw_user_info: Set(raw_user_info),
                code: Set(String::new()),
                state: Set(None),
                creator: operator.clone().map_or(NotSet, |value| Set(Some(value))),
                updater: operator.map_or(NotSet, |value| Set(Some(value))),
                create_time: Set(now),
                update_time: Set(now),
                tenant_id: Set(tenant.insert_id()?),
                ..Default::default()
            };
            // PostgreSQL 的主键列是 numeric(20,0)，不经 RETURNING 读回
            yudao_framework::db::insert_get_id(db, model).await?
        }
    };
    get_social_user(db, tenant, id)
        .await?
        .ok_or_else(|| Error::internal("社交用户不能为空"))
}

/// 未绑定的社交登录留给「账号密码登录并绑定」的接续记录：有效期与键。
const CONTINUATION_TTL_SECONDS: u64 = 600;
const CONTINUATION_KEY_PREFIX: &str = "social_auth_continuation:";

/// 接续记录的值：换码得到的社交用户与当时社交客户端的凭据指纹（[`client_fingerprint`]）。
/// 没有指纹的旧记录按配置已变更处理。
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Continuation {
    social_user_id: i64,
    #[serde(default)]
    client_fingerprint: String,
}

/// 键按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。
fn continuation_key(
    tenant_id: i64,
    user_type: i16,
    social_type: i32,
    code: &str,
    state: &str,
) -> String {
    let digest = Sha256::digest(format!("{code}\n{state}").as_bytes());
    format!(
        "{CONTINUATION_KEY_PREFIX}{tenant_id}:{user_type}:{social_type}:{}",
        hex::encode(digest)
    )
}

/// 管理端社交用户与其绑定的用户编号，对应 Java `SocialUserRespDTO`。
pub(crate) struct SocialUserWithBind {
    pub user_id: Option<i64>,
}

/// Java `getSocialUserByCode`（社交登录）：向平台换取用户并保存，再查绑定的用户。不在事务里，与 Java 一致。
///
/// 每次都校验并消费 state、向平台换码（Java 先按 `type + code + state` 查库，命中即复用、不再校验 state）。
/// 未绑定时写一条短时接续记录（[`CONTINUATION_TTL_SECONDS`]），供随后带同一 `code`、`state` 的账号密码登录
/// 在密码通过后一次性取用并绑定（见 [`bind_social_user`]）；已绑定的登录不读接续记录。
pub(crate) async fn get_social_user_by_code(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_type: i16,
    social_type: i32,
    code: &str,
    state: &str,
) -> Result<SocialUserWithBind> {
    let built = build_auth_request(ctx, tenant, social_type, user_type, None).await?;
    let user = get_auth_user(
        ctx,
        tenant,
        user_type,
        &built,
        social_type,
        Some(code),
        Some(state),
    )
    .await?;
    let social_user = save_social_user(&ctx.db, tenant, social_type, user, None).await?;
    let bind = select_one(
        bind_scoped(ctx.db.get_database_backend(), tenant)
            .filter(social_user_bind::Column::UserType.eq(user_type))
            .filter(social_user_bind::Column::SocialUserId.eq(social_user.id)),
        &ctx.db,
    )
    .await?;
    if bind.is_none() {
        let key = continuation_key(tenant.insert_id()?, user_type, social_type, code, state);
        let value = serde_json::to_string(&Continuation {
            social_user_id: social_user.id,
            client_fingerprint: built.client_fingerprint.clone(),
        })
        .map_err(Error::internal)?;
        let mut redis = ctx.redis.clone();
        let _: () = redis.set_ex(key, value, CONTINUATION_TTL_SECONDS).await?;
    }
    Ok(SocialUserWithBind {
        user_id: bind.map(|bind| bind.user_id),
    })
}

/// 绑定时社交用户的来源。
enum BindSource {
    /// 社交登录未绑定时留下的接续记录指向的社交用户。
    Continued(i64),
    /// 刚向平台换取的用户，在事务里保存。
    Fetched(Box<AuthUser>),
}

/// 绑定的用途：账号密码登录时可以取用社交登录留下的接续记录；个人中心绑定只向平台换码。
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum BindPurpose {
    Login,
    Profile,
}

/// Java `bindSocialUser`：取得社交用户后，在一个事务里锁定被绑定的用户、保存社交用户、删除该社交用户已有的绑定与
/// 该用户在同一平台的绑定，再插入新绑定。返回 openid。
///
/// 登录绑定（调用方已校验密码）先一次性取用接续记录（客户端须仍是记录时启用的那个，且凭据未原地更换），没有时与个人中心绑定一样
/// 校验并消费 state、向平台换码。平台请求在事务外。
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
    purpose: BindPurpose,
) -> Result<String> {
    let built = build_auth_request(ctx, tenant, social_type, user_type, None).await?;
    let mut source = None;
    if purpose == BindPurpose::Login {
        let key = continuation_key(tenant.insert_id()?, user_type, social_type, code, state);
        let mut redis = ctx.redis.clone();
        let value: Option<String> = redis.get_del(key).await?;
        if let Some(value) = value {
            let continuation: Continuation =
                serde_json::from_str(&value).map_err(Error::internal)?;
            if continuation.client_fingerprint != built.client_fingerprint {
                return Err(auth_failure("社交平台配置已变更，请重新授权"));
            }
            source = Some(BindSource::Continued(continuation.social_user_id));
        }
    }
    let source = match source {
        Some(source) => source,
        None => {
            let user = get_auth_user(
                ctx,
                tenant,
                user_type,
                &built,
                social_type,
                Some(code),
                Some(state),
            )
            .await?;
            BindSource::Fetched(Box::new(user))
        }
    };
    let txn = ctx.db.begin().await?;
    // 先锁被绑定的用户（本租户、未删除），同一用户的并发绑定依次执行，禁用的用户不再绑定；社交用户行随后由
    // 更新或加锁查询锁定
    use crate::entity::user as admin_user;
    let user = admin_user::Entity::find()
        .filter(admin_user::Column::Id.eq(user_id))
        .filter(tenant.condition(admin_user::Column::TenantId))
        .filter(not_deleted(admin_user::Entity))
        .lock_exclusive()
        .one(&txn)
        .await?
        .ok_or_else(|| Error::service(USER_NOT_EXISTS))?;
    if user.status == common_status::DISABLE {
        return Err(Error::service_args(USER_IS_DISABLE, &[&user.nickname]));
    }
    let social_user = match source {
        BindSource::Continued(id) => user_scoped(txn.get_database_backend(), tenant)
            .filter(social_user::Column::Id.eq(id))
            .lock_exclusive()
            .one(&txn)
            .await?
            .ok_or_else(|| auth_failure("社交用户不存在，请重新授权"))?,
        BindSource::Fetched(user) => {
            save_social_user(&txn, tenant, social_type, *user, operator.clone()).await?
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
    let now = yudao_framework::common::util::time::now();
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
    yudao_framework::db::insert_get_id(&txn, bind).await?;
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
///
/// 只删除本人与这个社交身份（同类型、同 openid 的社交用户）之间的绑定；Java 删除本人在该平台的全部绑定，
/// 传入别的 openid 也会解绑本人实际绑定的账号。本人没有绑定这个身份时什么都不删，仍返回成功。
pub(super) async fn unbind_social_user(
    ctx: &Ctx,
    tenant: &TenantCtx,
    user_id: i64,
    user_type: i16,
    social_type: Option<i32>,
    openid: Option<String>,
) -> Result<()> {
    let (Some(social_type), Some(openid)) = (social_type, openid) else {
        return Err(Error::service(SOCIAL_USER_NOT_FOUND));
    };
    let social_user_ids: Vec<i64> = user_scoped(ctx.db.get_database_backend(), tenant)
        .filter(social_user::Column::Type.eq(social_type))
        .filter(social_user::Column::Openid.eq(openid))
        .all(&ctx.db)
        .await?
        .into_iter()
        .map(|user| user.id)
        .collect();
    if social_user_ids.is_empty() {
        return Err(Error::service(SOCIAL_USER_NOT_FOUND));
    }
    use social_user_bind::Column;
    mark_deleted(social_user_bind::Entity::update_many())
        .filter(tenant.condition(Column::TenantId))
        .filter(Column::UserType.eq(user_type))
        .filter(Column::UserId.eq(user_id))
        .filter(Column::SocialType.eq(social_type))
        .filter(Column::SocialUserId.is_in(social_user_ids))
        .exec(&ctx.db)
        .await?;
    Ok(())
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
    use super::{clip, scrubbed_json, stored_json};
    use serde_json::json;

    #[test]
    fn credentials_are_removed_recursively() {
        let stored = stored_json(json!({
            "accessToken": "a", "refresh_token": "r", "openId": "o", "expireIn": 7200,
            "nested": [{"session_key": "s", "nick": "n"}], "code": "c", "corpId": "x",
        }))
        .unwrap();
        assert_eq!(
            stored,
            r#"{"corpId":"x","expireIn":7200,"nested":[{"nick":"n"}],"openId":"o"}"#
        );
        assert_eq!(
            scrubbed_json(r#"{"accessToken":"a","unionId":"u"}"#).as_deref(),
            Some(r#"{"unionId":"u"}"#)
        );
        assert_eq!(scrubbed_json("null").as_deref(), Some("null"));
        assert_eq!(scrubbed_json(r#"{"accessToken":"a","#), None);
    }

    #[test]
    fn oversized_json_is_replaced() {
        let stored = stored_json(json!({ "nick": "x".repeat(2000) })).unwrap();
        assert_eq!(stored, r#"{"truncated":true}"#);
    }

    #[test]
    fn clip_counts_chars() {
        assert_eq!(clip("芋道源码".to_string(), 2), "芋道");
        assert_eq!(clip("ab".to_string(), 2), "ab");
    }
}
