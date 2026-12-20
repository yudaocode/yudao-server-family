//! Java `JobServiceImpl`、`JobLogServiceImpl` 与对应 Mapper。

use chrono::NaiveDateTime;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::cron;
use super::dto::JobSaveReqVo;
use super::scheduler::JobScheduler;
use crate::entity::{job, job_log};
use crate::enums::error_code::{
    JOB_CHANGE_STATUS_EQUALS, JOB_CHANGE_STATUS_INVALID, JOB_CRON_EXPRESSION_VALID,
    JOB_HANDLER_BEAN_NOT_EXISTS, JOB_HANDLER_EXISTS, JOB_NOT_EXISTS, JOB_UPDATE_ONLY_NORMAL_STATUS,
};
use crate::enums::job_status;

fn jobs() -> sea_orm::Select<job::Entity> {
    job::Entity::find().filter(not_deleted(job::Entity))
}

pub(super) async fn get_job(db: &DatabaseConnection, id: i64) -> Result<Option<job::Model>> {
    Ok(jobs().filter(job::Column::Id.eq(id)).one(db).await?)
}

async fn validate_job_exists(db: &DatabaseConnection, id: Option<i64>) -> Result<job::Model> {
    let Some(id) = id else {
        return Err(Error::service(JOB_NOT_EXISTS));
    };
    get_job(db, id)
        .await?
        .ok_or_else(|| Error::service(JOB_NOT_EXISTS))
}

fn validate_cron_expression(expression: &str) -> Result<()> {
    if cron::is_valid(expression) {
        Ok(())
    } else {
        Err(Error::service(JOB_CRON_EXPRESSION_VALID))
    }
}

fn validate_job_handler_exists(scheduler: &JobScheduler, handler_name: &str) -> Result<()> {
    if scheduler.has_handler(handler_name) {
        Ok(())
    } else {
        Err(Error::service(JOB_HANDLER_BEAN_NOT_EXISTS))
    }
}

pub(super) async fn create_job(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    operator: Option<String>,
    req: JobSaveReqVo,
) -> Result<i64> {
    let cron_expression = req.cron_expression.unwrap_or_default();
    validate_cron_expression(&cron_expression)?;
    let handler_name = req.handler_name.unwrap_or_default();
    if jobs()
        .filter(job::Column::HandlerName.eq(handler_name.as_str()))
        .one(db)
        .await?
        .is_some()
    {
        return Err(Error::service(JOB_HANDLER_EXISTS));
    }
    validate_job_handler_exists(scheduler, &handler_name)?;
    let now = yudao_framework::common::util::time::now();
    // Java 先以 INIT 插入，加入 Quartz 后再改为 NORMAL（同一事务），结果等同直接插入 NORMAL
    let model = job::ActiveModel {
        name: Set(req.name.unwrap_or_default()),
        status: Set(job_status::NORMAL),
        handler_name: Set(handler_name),
        handler_param: Set(req.handler_param),
        cron_expression: Set(cron_expression),
        retry_count: Set(req.retry_count.unwrap_or_default()),
        retry_interval: Set(req.retry_interval.unwrap_or_default()),
        monitor_timeout: Set(req.monitor_timeout.unwrap_or(0)),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    let id = yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?
        .id;
    scheduler.reschedule(id).await?;
    Ok(id)
}

/// 只有开启状态可以修改；`handlerParam` 为 null 时不更新（MyBatis-Plus `updateById` 跳过 null）。
///
/// 处理器名改成其它未删除任务正在用的名字时报 `JOB_HANDLER_EXISTS`（与创建一致）。Java 不校验，
/// 库表也没有唯一索引；Java 改名后 Quartz 仍按旧名执行，Rust 按任务编号调度、执行新处理器。
/// Vue3 编辑时处理器名只读，正常不会改名。
pub(super) async fn update_job(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    operator: Option<String>,
    req: JobSaveReqVo,
) -> Result<()> {
    let cron_expression = req.cron_expression.unwrap_or_default();
    validate_cron_expression(&cron_expression)?;
    let job = validate_job_exists(db, req.id).await?;
    if job.status != job_status::NORMAL {
        return Err(Error::service(JOB_UPDATE_ONLY_NORMAL_STATUS));
    }
    let handler_name = req.handler_name.unwrap_or_default();
    validate_job_handler_exists(scheduler, &handler_name)?;
    if handler_name != job.handler_name
        && jobs()
            .filter(job::Column::HandlerName.eq(handler_name.as_str()))
            .filter(job::Column::Id.ne(job.id))
            .one(db)
            .await?
            .is_some()
    {
        return Err(Error::service(JOB_HANDLER_EXISTS));
    }
    use job::Column;
    let mut update = job::Entity::update_many()
        .col_expr(Column::Name, Expr::value(req.name.unwrap_or_default()))
        .col_expr(Column::HandlerName, Expr::value(handler_name))
        .col_expr(Column::CronExpression, Expr::value(cron_expression))
        .col_expr(
            Column::RetryCount,
            Expr::value(req.retry_count.unwrap_or_default()),
        )
        .col_expr(
            Column::RetryInterval,
            Expr::value(req.retry_interval.unwrap_or_default()),
        )
        .col_expr(
            Column::MonitorTimeout,
            Expr::value(req.monitor_timeout.unwrap_or(0)),
        )
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(param) = req.handler_param {
        update = update.col_expr(Column::HandlerParam, Expr::value(param));
    }
    update
        .filter(Column::Id.eq(job.id))
        .filter(not_deleted(job::Entity))
        .exec(db)
        .await?;
    scheduler.reschedule(job.id).await
}

pub(super) async fn update_job_status(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    operator: Option<String>,
    id: i64,
    status: i32,
) -> Result<()> {
    if status != i32::from(job_status::NORMAL) && status != i32::from(job_status::STOP) {
        return Err(Error::service(JOB_CHANGE_STATUS_INVALID));
    }
    let job = validate_job_exists(db, Some(id)).await?;
    if i32::from(job.status) == status {
        return Err(Error::service(JOB_CHANGE_STATUS_EQUALS));
    }
    job::Entity::update_many()
        .col_expr(job::Column::Status, Expr::value(status as i16))
        .col_expr(job::Column::Updater, Expr::value(operator))
        .col_expr(
            job::Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(job::Column::Id.eq(id))
        .exec(db)
        .await?;
    scheduler.reschedule(id).await
}

pub(super) async fn trigger_job(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    id: i64,
) -> Result<()> {
    let job = validate_job_exists(db, Some(id)).await?;
    scheduler.trigger(&job);
    Ok(())
}

/// 按 `infra_job` 全量重建调度：开启的重新调度，暂停的、已删除的停止调度。
pub(super) async fn sync_job(scheduler: &JobScheduler) -> Result<()> {
    let count = scheduler.sync_all().await?;
    tracing::info!(count, "[syncJob][同步完成]");
    Ok(())
}

pub(super) async fn delete_job(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    id: i64,
) -> Result<()> {
    validate_job_exists(db, Some(id)).await?;
    delete_job_list(db, scheduler, &[id]).await
}

pub(super) async fn delete_job_list(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(job::Entity::update_many())
        .filter(job::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    for id in ids {
        scheduler.reschedule(*id).await?;
    }
    Ok(())
}

pub(super) async fn get_job_page(
    db: &DatabaseConnection,
    page: PageParam,
    name: Option<String>,
    status: Option<i32>,
    handler_name: Option<String>,
) -> Result<PageResult<job::Model>> {
    use job::Column;
    let mut select = jobs();
    if let Some(name) = name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    if let Some(handler_name) = handler_name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::HandlerName.contains(handler_name));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 对应 `getJobNextTimes`：任务不存在返回空列表；表达式不合法时 Java 抛 `IllegalArgumentException`（系统异常）。
pub(super) async fn get_job_next_times(
    db: &DatabaseConnection,
    id: i64,
    count: i32,
) -> Result<Vec<NaiveDateTime>> {
    let Some(job) = get_job(db, id).await? else {
        return Ok(Vec::new());
    };
    cron::next_times(&job.cron_expression, count)
        .ok_or_else(|| Error::internal(format!("CRON 表达式不正确：{}", job.cron_expression)))
}

// ========== 日志 ==========

pub(super) async fn get_job_log(
    db: &DatabaseConnection,
    id: i64,
) -> Result<Option<job_log::Model>> {
    Ok(job_log::Entity::find()
        .filter(not_deleted(job_log::Entity))
        .filter(job_log::Column::Id.eq(id))
        .one(db)
        .await?)
}

pub(super) struct JobLogPageQuery {
    pub job_id: Option<i64>,
    pub handler_name: Option<String>,
    pub begin_time: Option<NaiveDateTime>,
    pub end_time: Option<NaiveDateTime>,
    pub status: Option<i32>,
}

pub(super) async fn get_job_log_page(
    db: &DatabaseConnection,
    page: PageParam,
    query: JobLogPageQuery,
) -> Result<PageResult<job_log::Model>> {
    use job_log::Column;
    let mut select = job_log::Entity::find().filter(not_deleted(job_log::Entity));
    if let Some(job_id) = query.job_id {
        select = select.filter(Column::JobId.eq(job_id));
    }
    if let Some(handler_name) = query.handler_name.filter(|value| !value.is_empty()) {
        select = select.filter(Column::HandlerName.contains(handler_name));
    }
    if let Some(begin_time) = query.begin_time {
        select = select.filter(Column::BeginTime.gte(begin_time));
    }
    if let Some(end_time) = query.end_time {
        select = select.filter(Column::EndTime.lte(end_time));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}
