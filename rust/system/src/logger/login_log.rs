//! 登录日志，对应 Java `LoginLogServiceImpl#createLoginLog`。`system_login_log` 按租户隔离。

use chrono::NaiveDateTime;
use sea_orm::{
    ActiveValue::{self, Set},
    ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::not_deleted;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::ClientInfo;
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::login_log::{self, Column, Entity, Model};

pub(crate) struct LoginLogCreate<'a> {
    pub log_type: i64,
    /// 未知用户时为 `None`，落库为 0（列默认值）
    pub user_id: Option<i64>,
    /// 日志主体的用户类型（`yudao_framework::common::enums::user_type`）：登录类为管理员，登出取令牌的用户类型。
    pub user_type: i16,
    pub username: &'a str,
    pub result: i16,
    /// 当前登录用户编号，写入 `creator`、`updater`（Java `DefaultDBFieldHandler#insertFill`）；没有登录用户时
    /// 不写这两列，落库为列默认值（Java 插入时跳过 null 字段）。
    pub operator: Option<String>,
}

/// 写一条登录日志，立即落库（Java 登录流程不在事务内，失败的登录也会留下日志）。
///
/// `trace_id` 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。
pub(crate) async fn create<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    client: &ClientInfo,
    log: LoginLogCreate<'_>,
) -> Result<()> {
    let created = yudao_framework::common::util::time::now();
    let operator = |value: &Option<String>| {
        value
            .clone()
            .map_or(ActiveValue::NotSet, |operator| Set(Some(operator)))
    };
    let model = login_log::ActiveModel {
        log_type: Set(log.log_type),
        trace_id: Set(String::new()),
        user_id: Set(log.user_id.unwrap_or(0)),
        user_type: Set(log.user_type),
        username: Set(truncate(log.username, 50)),
        result: Set(log.result),
        user_ip: Set(client.ip.clone()),
        user_agent: Set(truncate(&client.user_agent, 512)),
        creator: operator(&log.operator),
        create_time: Set(created),
        updater: operator(&log.operator),
        update_time: Set(created),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    yudao_framework::db::insert(db, model)
        .await?
        .exec(db)
        .await?;
    Ok(())
}

/// 按字符截断，避免超出列宽（Java 在 MySQL 严格模式下会报错；这里保守截断并保留日志）。
fn truncate(value: &str, max: usize) -> String {
    value.chars().take(max).collect()
}

pub(crate) struct LoginLogPageReq {
    pub user_ip: Option<String>,
    pub username: Option<String>,
    /// `true` 为成功（`result = 0`），`false` 为失败（`result > 0`）。
    pub status: Option<bool>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

/// Java `LoginLogMapper#selectPage`，`ORDER BY id DESC`。
pub(crate) async fn get_login_log_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    req: LoginLogPageReq,
) -> Result<PageResult<Model>> {
    let mut select = Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity));
    if let Some(ip) = req.user_ip.filter(|value| !value.is_empty()) {
        select = select.filter(Column::UserIp.contains(ip));
    }
    if let Some(username) = req.username.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Username.contains(username));
    }
    match req.status {
        Some(true) => select = select.filter(Column::Result.eq(0)),
        Some(false) => select = select.filter(Column::Result.gt(0)),
        None => {}
    }
    select = select.filter(between(Column::CreateTime, req.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(crate) async fn get_login_log<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(Entity::find()
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .one(db)
        .await?)
}
