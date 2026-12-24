//! 操作日志，对应 Java `OperateLogServiceImpl`、`LogRecordServiceImpl`。`system_operate_log` 按租户隔离。
//!
//! 写入时机见 rust/AGENTS.md 第 7 节：最外层 service 在事务提交成功后调用 [`dispatch`]，
//! 写入失败只记日志，不影响业务结果（Java 为 `@Async` 写入，失败同样不影响业务）。

use chrono::NaiveDateTime;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::Result;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::not_deleted;
use yudao_framework::operatelog::OperateLog;
use yudao_framework::security::Caller;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;

use crate::dict::dict_type::repo::between;
use crate::entity::operate_log::{self, Column, Entity, Model};

/// Java `@LogRecord` 的 `type`。
pub(crate) mod log_type {
    pub(crate) const SYSTEM_USER: &str = "SYSTEM 用户";
    pub(crate) const SYSTEM_ROLE: &str = "SYSTEM 角色";
}

fn truncate(value: &str, max: usize) -> String {
    value.chars().take(max).collect()
}

async fn create<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    caller: &Caller,
    log: OperateLog,
) -> Result<()> {
    let now = yudao_framework::common::util::time::now();
    let model = operate_log::ActiveModel {
        trace_id: Set(String::new()),
        user_id: Set(caller.user.id),
        user_type: Set(caller.user.user_type),
        r#type: Set(log.log_type.to_owned()),
        sub_type: Set(log.sub_type.to_owned()),
        biz_id: Set(log.biz_id),
        action: Set(truncate(&log.action, 2000)),
        success: Set(true),
        extra: Set(String::new()),
        request_method: Set(Some(caller.meta.method.clone())),
        request_url: Set(Some(truncate(&caller.meta.url, 255))),
        user_ip: Set(Some(caller.meta.client.ip.clone())),
        user_agent: Set(Some(truncate(&caller.meta.client.user_agent, 512))),
        creator: Set(caller.operator()),
        updater: Set(caller.operator()),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    yudao_framework::db::insert(db, model)
        .await?
        .exec(db)
        .await?;
    Ok(())
}

/// 事务提交成功后写入操作日志。`tenant` 是日志产生时的租户（创建租户时为新租户）。
pub(crate) async fn dispatch<C: ConnectionTrait>(
    db: &C,
    caller: &Caller,
    logs: Vec<(TenantCtx, OperateLog)>,
) {
    for (tenant, log) in logs {
        if let Err(error) = create(db, &tenant, caller, log.clone()).await {
            tracing::error!(%error, ?log, "写入操作日志失败");
        }
    }
}

pub(crate) struct OperateLogPageReq {
    pub user_id: Option<i64>,
    pub biz_id: Option<i64>,
    pub log_type: Option<String>,
    pub sub_type: Option<String>,
    pub action: Option<String>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

/// Java `OperateLogMapper#selectPage`，`ORDER BY id DESC`。
pub(crate) async fn get_operate_log_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    req: OperateLogPageReq,
) -> Result<PageResult<Model>> {
    let mut select = Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity));
    if let Some(user_id) = req.user_id {
        select = select.filter(Column::UserId.eq(user_id));
    }
    if let Some(biz_id) = req.biz_id {
        select = select.filter(Column::BizId.eq(biz_id));
    }
    for (column, value) in [
        (Column::Type, req.log_type),
        (Column::SubType, req.sub_type),
        (Column::Action, req.action),
    ] {
        if let Some(value) = value.filter(|value| has_text(value)) {
            select = select.filter(column.contains(value));
        }
    }
    select = select.filter(between(Column::CreateTime, req.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

pub(crate) async fn get_operate_log<C: ConnectionTrait>(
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
