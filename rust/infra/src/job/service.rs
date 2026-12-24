//! Java `JobServiceImpl`、`JobLogServiceImpl` 与对应 Mapper。

use chrono::{NaiveDateTime, Utc};
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection, DatabaseTransaction,
    EntityTrait, IsolationLevel, QueryFilter, QueryOrder, QuerySelect, TransactionTrait,
};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::cron::{self, Cron};
use super::dto::JobSaveReqVo;
use super::scheduler::JobScheduler;
use crate::entity::{config, job, job_log};
use crate::enums::error_code::{
    JOB_CHANGE_STATUS_EQUALS, JOB_CHANGE_STATUS_INVALID, JOB_CRON_EXPRESSION_VALID,
    JOB_HANDLER_BEAN_NOT_EXISTS, JOB_HANDLER_EXISTS, JOB_NOT_EXISTS, JOB_UPDATE_ONLY_NORMAL_STATUS,
};
use crate::enums::{config_type, job_status};

fn jobs() -> sea_orm::Select<job::Entity> {
    job::Entity::find().filter(not_deleted(job::Entity))
}

/// 开启创建、修改任务的事务。集群模式锁定系统内置配置的首行（系统配置不能删除或改类型），使处理器名的查重到
/// 提交在实例间串行，空任务表同样有效；查重在 READ COMMITTED 下读到前一事务已提交的结果。单实例只靠
/// [`JobScheduler::write_guard`]。
async fn begin_write(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
) -> Result<DatabaseTransaction> {
    let txn = db
        .begin_with_config(Some(IsolationLevel::ReadCommitted), None)
        .await?;
    if scheduler.is_cluster() {
        config::Entity::find()
            .filter(config::Column::Type.eq(config_type::SYSTEM))
            .order_by_asc(config::Column::Id)
            .lock_exclusive()
            .one(&txn)
            .await?
            .ok_or_else(|| Error::internal("缺少用于定时任务加锁的系统内置配置"))?;
    }
    Ok(txn)
}

pub(super) async fn get_job<C: ConnectionTrait>(db: &C, id: i64) -> Result<Option<job::Model>> {
    Ok(jobs().filter(job::Column::Id.eq(id)).one(db).await?)
}

async fn validate_job_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<job::Model> {
    let Some(id) = id else {
        return Err(Error::service(JOB_NOT_EXISTS));
    };
    get_job(db, id)
        .await?
        .ok_or_else(|| Error::service(JOB_NOT_EXISTS))
}

fn validate_cron_expression(expression: &str) -> Result<Cron> {
    cron::parse(expression).ok_or_else(|| Error::service(JOB_CRON_EXPRESSION_VALID))
}

/// Quartz 加入或更新触发器时，表达式之后再也不会触发（如过去的年份）则抛
/// `SchedulerException`，Java 按系统异常返回并回滚事务。
fn validate_cron_fires(cron: &Cron) -> Result<()> {
    cron::first_utc(cron, Utc::now())
        .map(|_| ())
        .ok_or_else(|| {
            Error::internal("Based on configured schedule, the given trigger will never fire.")
        })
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
    let cron = validate_cron_expression(&cron_expression)?;
    // 处理器名的查重与写入在同一把写锁内（Java 以 Quartz 的 JobKey 即处理器名保证唯一），
    // 其间等待写锁或行锁的时间也算在「最后一次触发已过」的判断里
    let _write = scheduler.write_guard().await;
    let txn = begin_write(db, scheduler).await?;
    let handler_name = req.handler_name.unwrap_or_default();
    // Java `selectByHandlerName` 为 selectOne：历史数据已有多条同名时是系统异常
    let same_name = jobs().filter(job::Column::HandlerName.eq(handler_name.as_str()));
    if yudao_framework::db::select_one(same_name, &txn)
        .await?
        .is_some()
    {
        return Err(Error::service(JOB_HANDLER_EXISTS));
    }
    validate_job_handler_exists(scheduler, &handler_name)?;
    let now = yudao_framework::common::util::time::now();
    // Java 先以 INIT 插入，加入 Quartz 后再改为 NORMAL（同一事务），结果等同直接插入 NORMAL。
    // 插入失败（MySQL 负数编号回填越界、主键冲突）或加入 Quartz 失败（表达式不再触发）都整体回滚。
    let model = job::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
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
    };
    let id = yudao_framework::db::insert_get_id(&txn, model).await?;
    validate_cron_fires(&cron)?;
    txn.commit().await?;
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
    let cron = validate_cron_expression(&cron_expression)?;
    let _write = scheduler.write_guard().await;
    let txn = begin_write(db, scheduler).await?;
    let job = validate_job_exists(&txn, req.id).await?;
    if job.status != job_status::NORMAL {
        return Err(Error::service(JOB_UPDATE_ONLY_NORMAL_STATUS));
    }
    let handler_name = req.handler_name.unwrap_or_default();
    validate_job_handler_exists(scheduler, &handler_name)?;
    if handler_name != job.handler_name
        && jobs()
            .filter(job::Column::HandlerName.eq(handler_name.as_str()))
            .filter(job::Column::Id.ne(job.id))
            .one(&txn)
            .await?
            .is_some()
    {
        return Err(Error::service(JOB_HANDLER_EXISTS));
    }
    // Java 先 updateById 再更新 Quartz 触发器，后者失败时整体回滚：写库之后再判断（写库可能在等行锁，
    // 等待期间最后一次触发时间已过），失败则回滚事务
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
        .exec(&txn)
        .await?;
    validate_cron_fires(&cron)?;
    txn.commit().await?;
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
    let _write = scheduler.write_guard().await;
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
    scheduler.change_status(id).await
}

/// 任务不存在时报 `JOB_NOT_EXISTS`；校验与排队在调度器的协调锁内完成，删除随后取消尚未开始的排队。
pub(super) async fn trigger_job(scheduler: &JobScheduler, id: i64) -> Result<()> {
    scheduler.trigger(id).await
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
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    let _write = scheduler.write_guard().await;
    validate_job_exists(db, Some(id)).await?;
    delete_locked(db, scheduler, operator, &[id]).await
}

pub(super) async fn delete_job_list(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    let _write = scheduler.write_guard().await;
    delete_locked(db, scheduler, operator, ids).await
}

/// Java `deleteById`/`deleteByIds` 带更新填充：写 `updater`、`update_time`。
async fn delete_locked(
    db: &DatabaseConnection,
    scheduler: &JobScheduler,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    mark_deleted_by(job::Entity::update_many(), operator)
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
    if let Some(name) = name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    if let Some(handler_name) = handler_name.filter(|value| has_text(value)) {
        select = select.filter(Column::HandlerName.contains(handler_name));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// `get_next_times` 的个数上限（Family 约定，见 AGENTS.md 定时任务一节）。
const NEXT_TIMES_MAX: i32 = 10_000;

/// 对应 `getJobNextTimes`：任务不存在返回空列表；表达式不合法时 Java 抛 `IllegalArgumentException`（系统异常）。
pub(super) async fn get_job_next_times(
    db: &DatabaseConnection,
    id: i64,
    count: i32,
) -> Result<Vec<NaiveDateTime>> {
    let Some(job) = get_job(db, id).await? else {
        return Ok(Vec::new());
    };
    // Java `new ArrayList<>(count)` 对负数抛 IllegalArgumentException；Family 另限制上限，超过同为系统异常
    if !(0..=NEXT_TIMES_MAX).contains(&count) {
        return Err(Error::internal(format!("Illegal Capacity: {count}")));
    }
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
    if let Some(handler_name) = query.handler_name.filter(|value| has_text(value)) {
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invalid_and_expired_cron_have_distinct_errors() {
        assert!(matches!(
            validate_cron_expression("invalid"),
            Err(Error::Service { code, .. }) if code == JOB_CRON_EXPRESSION_VALID.code
        ));
        let expired = validate_cron_expression("0 0 0 1 1 ? 2000").unwrap();
        assert!(matches!(
            validate_cron_fires(&expired),
            Err(Error::Internal(_))
        ));
        let daily = validate_cron_expression("0 0 0 * * ?").unwrap();
        validate_cron_fires(&daily).unwrap();
    }
}
