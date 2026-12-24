//! Java `NoticeServiceImpl` 与 `NoticeMapper`：没有事务、缓存和操作日志。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::NotSet, ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter,
    QueryOrder,
};
use yudao_framework::common::enums::user_type;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};
use yudao_module_infra::api::{SseSenderApi, WebSocketSenderApi};

use super::dto::{NoticePushContent, NoticeSaveReqVo};
use crate::entity::notice::{ActiveModel, Column, Entity, Model};
use crate::enums::error_code::NOTICE_NOT_FOUND;
use crate::support::small_int;

/// 推送类型，对应 Java `notice-push`。
const NOTICE_PUSH: &str = "notice-push";

fn scoped(tenant: &TenantCtx) -> sea_orm::Select<Entity> {
    Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
}

pub(super) async fn get_notice<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<Model>> {
    Ok(scoped(tenant).filter(Column::Id.eq(id)).one(db).await?)
}

async fn validate_notice_exists<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Model> {
    get_notice(db, tenant, id)
        .await?
        .ok_or_else(|| Error::service(NOTICE_NOT_FOUND))
}

pub(super) async fn create_notice<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: NoticeSaveReqVo,
) -> Result<i64> {
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        title: Set(req.title.unwrap_or_default()),
        r#type: Set(small_int(req.r#type.unwrap_or_default())?),
        // 金仓允许 NULL，写入前拒绝，避免 INSERT RETURNING 解码失败时已留下空正文。
        content: Set(req
            .content
            .ok_or_else(|| Error::internal("system_notice.content 不能为 null"))?),
        status: match req.status {
            Some(status) => Set(small_int(status)?),
            None => NotSet,
        },
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant.insert_id()?),
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// `id` 为空时 Java 跳过存在性校验、更新 0 行，照样返回成功。为空的字段不更新。
pub(super) async fn update_notice<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    operator: Option<String>,
    req: NoticeSaveReqVo,
) -> Result<()> {
    let Some(id) = req.id else {
        return Ok(());
    };
    validate_notice_exists(db, tenant, id).await?;
    let mut update = Entity::update_many()
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(title) = req.title {
        update = update.col_expr(Column::Title, Expr::value(title));
    }
    if let Some(kind) = req.r#type {
        update = update.col_expr(Column::Type, Expr::value(small_int(kind)?));
    }
    if let Some(content) = req.content {
        update = update.col_expr(Column::Content, Expr::value(content));
    }
    if let Some(status) = req.status {
        update = update.col_expr(Column::Status, Expr::value(small_int(status)?));
    }
    update
        .filter(Column::Id.eq(id))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_notice<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
    operator: Option<String>,
) -> Result<()> {
    validate_notice_exists(db, tenant, id).await?;
    delete_notice_list(db, tenant, &[id], operator).await
}

/// `deleteById`/`deleteByIds`：带更新填充（updater 为删除人，update_time 为应用时钟）。
pub(super) async fn delete_notice_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    ids: &[i64],
    operator: Option<String>,
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(Entity::update_many(), operator)
        .filter(Column::Id.is_in(ids.iter().copied()))
        .filter(tenant.condition(Column::TenantId))
        .exec(db)
        .await?;
    Ok(())
}

/// `title LIKE`、`status =`，`ORDER BY id DESC`。
pub(super) async fn get_notice_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    title: Option<String>,
    status: Option<i32>,
) -> Result<PageResult<Model>> {
    let mut select = scoped(tenant);
    if let Some(title) = title.filter(|value| has_text(value)) {
        select = select.filter(Column::Title.contains(title));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 推送给当前租户的全部在线管理员。公告不存在时 Java `Assert.notNull` 抛出，落入系统异常。
/// SSE 未开启时与 Java `SseSenderApiImpl`（发送器未注入则直接返回）一样不推送、返回成功。
pub(super) async fn push_notice<C: ConnectionTrait>(
    db: &C,
    websocket: &WebSocketSenderApi,
    sse: &SseSenderApi,
    tenant: &TenantCtx,
    id: i64,
    transport: Option<&str>,
) -> Result<()> {
    let notice = get_notice(db, tenant, id)
        .await?
        .ok_or_else(|| Error::internal("公告不能为空"))?;
    let content =
        serde_json::to_string(&NoticePushContent::from(notice)).map_err(Error::internal)?;
    let tenant_id = tenant.required_id("推送公告")?;
    match transport.unwrap_or("WEBSOCKET") {
        "WEBSOCKET" => {
            websocket
                .send(user_type::ADMIN, None, tenant_id, NOTICE_PUSH, content)
                .await?;
        }
        "SSE" => {
            sse.send(user_type::ADMIN, None, tenant_id, NOTICE_PUSH, content)
                .await?;
        }
        _ => return Err(Error::of(400, "推送方式必须是 WEBSOCKET 或 SSE")),
    }
    Ok(())
}
