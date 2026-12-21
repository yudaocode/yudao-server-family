//! 默认本地调度，可选 Redis 集群调度，替代 Java Quartz（`SchedulerManager` + `JobHandlerInvoker`）。
//!
//! - 每个开启（NORMAL）的任务一个 tokio 任务：按 CRON 算出下次触发时间、睡到点、执行。
//!   错过的触发（执行超时、停机期间）不补跑，下次从当前时间重新计算。
//! - 同一处理器同一时刻只执行一次（对应 `@DisallowConcurrentExecution`），手动触发也排队。
//! - 失败后按 `retryCount`、`retryInterval`（毫秒）立即重试，每次执行写一条 `infra_job_log`，
//!   `execute_index` 从 1 递增。手动触发不重试（Java `triggerJob` 不带重试参数）。
//! - 集群模式下定期同步任务，使用 Redis 计划水位和处理器锁协调多实例。
//! - 内存调度以数据库为准：启动、单个任务重新调度、「同步」都在同一把协调锁里先读库、再整体替换
//!   对应的调度，因此并发的修改、暂停、删除按读库先后收敛到最后一次读到的状态，旧调度不会复活。
//!   读库失败时不改动当前调度、返回错误，可再次操作或调用「同步」修复。
//! - 任务写操作（创建、修改、状态、删除）在同一把写锁内串行，处理器名查重与写入、提交、调度更新不交错；
//!   handler 把写操作放到独立任务执行，客户端断开不取消已开始的写库。手动触发在协调锁内确认任务存在后排队，
//!   任务随后被删除（含「同步」发现库里已删）时，尚未开始执行的排队取消，已开始的不打断。
//! - 处理器未在本服务注册的开启任务：「同步」和单个任务的修改、开启与 Java 一样照常调度，到点写失败日志
//!   并按配置重试；**启动时**跳过并记警告。Java 启动时只恢复 Quartz 存储（`qrtz_*`）里已有的任务，全新的
//!   种子库没有 Quartz 数据，什么都不跑；而根 SQL 的 `infra_job` 里有四个开启的其它模块任务（如每 5 秒的
//!   `ai2IndexJob`），启动即全量调度会持续写失败日志。CRON 不可解析的一律跳过并记警告。

use std::collections::HashMap;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use chrono::{TimeZone, Utc};
use sea_orm::sea_query::Expr;
use sea_orm::{ActiveValue::Set, ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter};
use tokio::task::AbortHandle;
use yudao_framework::db::not_deleted;
use yudao_framework::job::{JobHandler, JobHandlers};

use super::cluster::Lease;
use super::cron;
use crate::entity::{job, job_log};
use crate::enums::error_code::JOB_NOT_EXISTS;
use crate::enums::{job_log_status, job_status};
use yudao_framework::redis::RedisConnection;

/// `infra_job_log.result` 的列宽。
const RESULT_MAX_CHARS: usize = 4000;

/// 处理器未注册的开启任务怎么处理：启动时跳过，「同步」与单个任务改动时照常调度。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Unknown {
    Skip,
    Refresh,
    Schedule,
}

/// 调度器句柄，可廉价克隆。
#[derive(Clone)]
pub struct JobScheduler {
    inner: Arc<Inner>,
}

struct Scheduled {
    model: job::Model,
    handle: AbortHandle,
}

struct Inner {
    cluster: Option<RedisConnection>,
    db: DatabaseConnection,
    handlers: HashMap<String, Arc<dyn JobHandler>>,
    tasks: Mutex<HashMap<i64, Scheduled>>,
    locks: Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>,
    /// 读库与改调度表的协调锁。
    reconcile: tokio::sync::Mutex<()>,
    /// 任务写操作（创建、修改、状态、删除）的串行锁：处理器名查重与写入、事务提交与调度更新不交错。
    /// 加锁顺序固定为写锁、协调锁。
    write: tokio::sync::Mutex<()>,
    /// 手动触发中尚未开始执行的排队（按任务编号），任务被删除时取消。
    triggers: Mutex<HashMap<i64, Vec<Arc<Trigger>>>>,
}

const QUEUED: u8 = 0;
const STARTED: u8 = 1;
const CANCELLED: u8 = 2;

/// 一次手动触发的排队状态：只有仍在排队时才能被取消，开始执行后不再打断。
pub(crate) struct Trigger(AtomicU8);

impl Trigger {
    fn start(&self) -> bool {
        self.0
            .compare_exchange(QUEUED, STARTED, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
    }

    fn cancel(&self) {
        let _ = self
            .0
            .compare_exchange(QUEUED, CANCELLED, Ordering::SeqCst, Ordering::SeqCst);
    }
}

fn matches_definition(old: &job::Model, current: &job::Model, manual: bool) -> bool {
    (manual || current.status == job_status::NORMAL)
        && old.handler_name == current.handler_name
        && old.handler_param == current.handler_param
        && old.cron_expression == current.cron_expression
        && old.retry_count == current.retry_count
        && old.retry_interval == current.retry_interval
}

impl JobScheduler {
    pub(crate) fn new(
        db: DatabaseConnection,
        handlers: JobHandlers,
        cluster: Option<RedisConnection>,
    ) -> Self {
        let handlers = handlers
            .into_iter()
            .map(|handler| (handler.name().to_string(), handler))
            .collect();
        Self {
            inner: Arc::new(Inner {
                cluster,
                db,
                handlers,
                tasks: Mutex::new(HashMap::new()),
                locks: Mutex::new(HashMap::new()),
                reconcile: tokio::sync::Mutex::new(()),
                write: tokio::sync::Mutex::new(()),
                triggers: Mutex::new(HashMap::new()),
            }),
        }
    }

    /// 任务写操作的串行锁，持有到写库提交与调度更新完成。
    pub(crate) async fn write_guard(&self) -> tokio::sync::MutexGuard<'_, ()> {
        self.inner.write.lock().await
    }

    fn triggers(&self) -> std::sync::MutexGuard<'_, HashMap<i64, Vec<Arc<Trigger>>>> {
        self.inner
            .triggers
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    /// 取消任务尚未开始执行的手动触发排队。
    fn cancel_triggers(&self, id: i64) {
        let queued = self.triggers().remove(&id).unwrap_or_default();
        for trigger in queued {
            trigger.cancel();
        }
    }

    /// 处理器是否已注册（对应 Java 按 Bean 名查找 `JobHandler`）。
    pub(crate) fn has_handler(&self, name: &str) -> bool {
        self.inner.handlers.contains_key(name)
    }

    /// 启动时加载 `infra_job` 里开启且处理器已注册的任务，返回调度的任务数。
    pub async fn start(&self) -> yudao_framework::Result<usize> {
        let count = self.reconcile_all(Unknown::Skip).await?;
        if self.inner.cluster.is_some() {
            let weak = Arc::downgrade(&self.inner);
            tokio::spawn(async move {
                loop {
                    tokio::time::sleep(Duration::from_secs(1)).await;
                    let Some(inner) = weak.upgrade() else { break };
                    let _ = Self { inner }.reconcile_all(Unknown::Refresh).await;
                }
            });
        }
        tracing::info!(count, "定时任务调度已启动");
        Ok(count)
    }

    /// 「同步」：按 `infra_job` 全量对齐，开启的重新调度（含处理器未注册的，同 Java），暂停的、
    /// 已删除的（含直接在库里删除的）停止调度。返回调度中的任务数。读库失败时不改动当前调度。
    pub(crate) async fn sync_all(&self) -> yudao_framework::Result<usize> {
        self.reconcile_all(Unknown::Schedule).await
    }

    async fn reconcile_all(&self, unknown: Unknown) -> yudao_framework::Result<usize> {
        let _guard = self.inner.reconcile.lock().await;
        let jobs = job::Entity::find()
            .filter(not_deleted(job::Entity))
            .all(&self.inner.db)
            .await
            .inspect_err(|error| tracing::error!(%error, "读取定时任务失败，保留当前调度"))?;
        let present: std::collections::HashSet<i64> = jobs.iter().map(|job| job.id).collect();
        let stale: Vec<i64> = self
            .tasks()
            .keys()
            .copied()
            .filter(|id| !present.contains(id))
            .collect();
        for id in stale {
            tracing::info!(id, "定时任务已不在库中，停止调度");
            self.unschedule(id);
        }
        // 暂停的任务不在调度表里，但可能有排队中的手动触发
        let queued: Vec<i64> = self.triggers().keys().copied().collect();
        for id in queued.into_iter().filter(|id| !present.contains(id)) {
            self.cancel_triggers(id);
        }
        let mut count = 0;
        for model in jobs {
            if unknown == Unknown::Refresh
                && self
                    .tasks()
                    .get(&model.id)
                    .is_some_and(|task| task.model == model)
            {
                count += 1;
                continue;
            }
            if self.apply(model.id, Some(model), unknown) {
                count += 1;
            }
        }
        Ok(count)
    }

    /// 按数据库里的最新状态重新调度单个任务。读库失败时不改动当前调度。
    pub(crate) async fn reschedule(&self, id: i64) -> yudao_framework::Result<()> {
        let _guard = self.inner.reconcile.lock().await;
        let model = job::Entity::find()
            .filter(not_deleted(job::Entity))
            .filter(job::Column::Id.eq(id))
            .one(&self.inner.db)
            .await
            .inspect_err(|error| tracing::error!(id, %error, "读取定时任务失败，保留当前调度"))?;
        if model.is_none() {
            self.cancel_triggers(id);
        }
        self.apply(id, model, Unknown::Schedule);
        Ok(())
    }

    /// 在协调锁内把一个任务的调度替换为 `model` 对应的状态，返回是否在调度中。
    fn apply(&self, id: i64, model: Option<job::Model>, unknown: Unknown) -> bool {
        self.unschedule(id);
        let Some(model) = model.filter(|model| model.status == job_status::NORMAL) else {
            return false;
        };
        if !self.has_handler(&model.handler_name) {
            if unknown == Unknown::Refresh {
                return false;
            }
            if unknown == Unknown::Skip {
                tracing::warn!(id, handler = %model.handler_name, "定时任务的处理器未注册，启动时跳过；「同步」后按 Java 调度");
                return false;
            }
            tracing::warn!(id, handler = %model.handler_name, "定时任务的处理器未注册，到点将写失败日志");
        }
        self.schedule(model)
    }

    fn tasks(&self) -> std::sync::MutexGuard<'_, HashMap<i64, Scheduled>> {
        // 锁内只做表操作，不会 panic；中毒时沿用里面的数据
        self.inner
            .tasks
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    /// 调度中的任务编号（测试用）。
    pub fn scheduled_ids(&self) -> Vec<i64> {
        let mut ids: Vec<i64> = self.tasks().keys().copied().collect();
        ids.sort_unstable();
        ids
    }

    fn unschedule(&self, id: i64) {
        if let Some(handle) = self.tasks().remove(&id) {
            handle.handle.abort();
        }
    }

    fn schedule(&self, model: job::Model) -> bool {
        let Some(expression) = cron::parse(&model.cron_expression) else {
            tracing::warn!(id = model.id, cron = %model.cron_expression, "CRON 表达式不正确，跳过调度");
            return false;
        };
        let id = model.id;
        let snapshot = model.clone();
        let this = self.clone();
        let handle = tokio::spawn(async move {
            let zone = yudao_framework::common::util::time::time_zone();
            let mut last = None;
            loop {
                let now = yudao_framework::common::util::time::now();
                let from = last.filter(|last| *last > now).unwrap_or(now);
                let Some(next) = cron::next_after(&expression, from) else {
                    tracing::info!(id, "定时任务没有下一次触发时间");
                    return;
                };
                let at = zone
                    .from_local_datetime(&next)
                    .earliest()
                    .map(|time| time.with_timezone(&Utc));
                let wait = at
                    .and_then(|at| (at - Utc::now()).to_std().ok())
                    .unwrap_or_default();
                tokio::time::sleep(wait).await;
                last = Some(next);
                // 执行放到独立任务：取消调度（修改、暂停、删除）不打断正在执行的任务
                let runner = this.clone();
                let model = model.clone();
                if this.inner.cluster.is_some() {
                    // 集群模式不能等待上次执行结束，忙锁也要记录本次计划水位。
                    if let Some(at) = at {
                        tokio::spawn(async move {
                            runner.dispatch(model, Some(at.timestamp()), None).await;
                        });
                    }
                } else {
                    let _ = tokio::spawn(async move {
                        runner.dispatch(model, None, None).await;
                    })
                    .await;
                }
            }
        });
        if let Some(old) = self.tasks().insert(
            id,
            Scheduled {
                model: snapshot,
                handle: handle.abort_handle(),
            },
        ) {
            old.handle.abort();
        }
        true
    }

    /// 立即执行一次，不重试，对应 Java `SchedulerManager#triggerJob`。异步执行，调用方不等待结果。
    ///
    /// 在协调锁内读库确认任务未删除并登记排队；任务随后被删除（`reschedule`、「同步」）时，
    /// 尚未开始执行的排队取消（Quartz 删除任务时一并移除其触发器），已开始的不打断。
    pub(crate) async fn trigger(&self, id: i64) -> yudao_framework::Result<()> {
        let _guard = self.inner.reconcile.lock().await;
        let model = job::Entity::find()
            .filter(not_deleted(job::Entity))
            .filter(job::Column::Id.eq(id))
            .one(&self.inner.db)
            .await?
            .ok_or_else(|| yudao_framework::Error::service(JOB_NOT_EXISTS))?;
        let trigger = Arc::new(Trigger(AtomicU8::new(QUEUED)));
        self.triggers().entry(id).or_default().push(trigger.clone());
        let runner = self.clone();
        tokio::spawn(async move {
            runner.dispatch(model, None, Some(trigger.clone())).await;
            let mut queues = runner.triggers();
            if let Some(queue) = queues.get_mut(&id) {
                queue.retain(|queued| !Arc::ptr_eq(queued, &trigger));
                if queue.is_empty() {
                    queues.remove(&id);
                }
            }
        });
        Ok(())
    }

    fn lock_for(&self, handler_name: &str) -> Arc<tokio::sync::Mutex<()>> {
        self.inner
            .locks
            .lock()
            .expect("处理器锁表")
            .entry(handler_name.to_string())
            .or_default()
            .clone()
    }

    async fn dispatch(
        &self,
        model: job::Model,
        planned: Option<i64>,
        trigger: Option<Arc<Trigger>>,
    ) {
        let Some(redis) = &self.inner.cluster else {
            let lock = self.lock_for(&model.handler_name);
            let _guard = lock.lock().await;
            self.execute(&model, trigger.as_deref(), None).await;
            return;
        };
        let lease = Lease::new(redis.clone(), &model);
        loop {
            if trigger
                .as_ref()
                .is_some_and(|t| t.0.load(Ordering::SeqCst) == CANCELLED)
            {
                return;
            }
            match lease.claim(planned).await {
                Ok(status) if status == "ok" => break,
                Ok(status) if status == "busy" && trigger.is_some() => {
                    tokio::time::sleep(Duration::from_millis(200)).await
                }
                Ok(_) => return,
                Err(error) => {
                    tracing::error!(id=model.id,%error,"集群任务认领失败");
                    return;
                }
            }
        }
        lease
            .run(async {
                // 取得租约后再普通读库，管理接口的事务不参与认领。
                let current = job::Entity::find_by_id(model.id)
                    .filter(not_deleted(job::Entity))
                    .one(&self.inner.db)
                    .await;
                match current {
                    Ok(Some(row)) if matches_definition(&model, &row, trigger.is_some()) => {
                        self.execute(&model, trigger.as_deref(), Some(&lease)).await
                    }
                    Ok(_) => {
                        let _ = self.reconcile_all(Unknown::Refresh).await;
                    }
                    Err(error) => tracing::error!(id=model.id,%error,"复核集群任务失败"),
                }
            })
            .await;
    }

    /// 对应 `JobHandlerInvoker#executeInternal` 与 `handleException`。
    async fn execute(&self, model: &job::Model, trigger: Option<&Trigger>, lease: Option<&Lease>) {
        if trigger.is_some_and(|t| !t.start()) {
            return;
        }
        let job_id = model.id;
        let handler_name = &model.handler_name;
        let param = model.handler_param.as_deref();
        let retry_count = if trigger.is_some() {
            0
        } else {
            model.retry_count
        };
        let retry_interval = model.retry_interval;
        let mut refire_count = 0;
        loop {
            if refire_count > 0
                && let Some(lease) = lease
                && !lease.renew().await
            {
                tracing::warn!(job_id, "失去租约，停止重试");
                return;
            }
            let begin = yudao_framework::common::util::time::now();
            let log_id = match self
                .create_log(job_id, handler_name, param, refire_count + 1, begin)
                .await
            {
                Ok(id) => Some(id),
                Err(error) => {
                    tracing::error!(job_id, %error, "创建定时任务日志失败");
                    None
                }
            };
            let result = if log_id.is_some() || lease.is_none() {
                self.invoke(handler_name, param).await
            } else {
                Err("创建定时任务日志失败".to_owned())
            };
            let end = yudao_framework::common::util::time::now();
            let duration = (end - begin).num_milliseconds().clamp(0, i32::MAX as i64) as i32;
            let success = result.is_ok();
            let data = match result {
                Ok(data) => data,
                Err(message) => message,
            };
            if let Some(log_id) = log_id
                && let Err(error) = self.finish_log(log_id, end, duration, success, &data).await
            {
                tracing::error!(job_id, log_id, %error, "记录定时任务执行日志失败");
            }
            if success || refire_count >= retry_count {
                if !success {
                    tracing::warn!(job_id, handler = handler_name, result = %data, "定时任务执行失败");
                }
                return;
            }
            if retry_interval > 0 {
                tokio::time::sleep(Duration::from_millis(retry_interval as u64)).await;
            }
            refire_count += 1;
        }
    }

    /// 执行处理器，panic 也记为失败。
    async fn invoke(&self, handler_name: &str, param: Option<&str>) -> Result<String, String> {
        let Some(handler) = self.inner.handlers.get(handler_name).cloned() else {
            return Err(format!(
                "NoSuchBeanDefinitionException: No bean named '{handler_name}' available"
            ));
        };
        let param = param.map(str::to_string);
        // 租约丢失时丢弃 JoinSet，不能让已分离的处理器继续运行。
        let mut running = tokio::task::JoinSet::new();
        running.spawn(async move { handler.execute(param.as_deref()).await });
        match running.join_next().await.expect("已启动一个处理器") {
            Ok(Ok(data)) => Ok(data),
            Ok(Err(error)) => Err(error.to_string()),
            Err(error) => Err(format!("执行异常：{error}")),
        }
    }

    async fn create_log(
        &self,
        job_id: i64,
        handler_name: &str,
        param: Option<&str>,
        execute_index: i32,
        begin: chrono::NaiveDateTime,
    ) -> yudao_framework::Result<i64> {
        let now = yudao_framework::common::util::time::now();
        let model = job_log::ActiveModel {
            job_id: Set(job_id),
            handler_name: Set(handler_name.to_string()),
            handler_param: Set(param.map(str::to_string)),
            execute_index: Set(execute_index.clamp(0, i16::MAX as i32) as i16),
            begin_time: Set(begin),
            end_time: Set(None),
            duration: Set(None),
            status: Set(job_log_status::RUNNING),
            result: Set(None),
            creator: Set(None),
            updater: Set(None),
            create_time: Set(now),
            update_time: Set(now),
            ..Default::default()
        };
        Ok(yudao_framework::db::insert(&self.inner.db, model)
            .await?
            .exec_with_returning(&self.inner.db)
            .await?
            .id)
    }

    async fn finish_log(
        &self,
        id: i64,
        end: chrono::NaiveDateTime,
        duration: i32,
        success: bool,
        data: &str,
    ) -> yudao_framework::Result<()> {
        use job_log::Column;
        let status = if success {
            job_log_status::SUCCESS
        } else {
            job_log_status::FAILURE
        };
        let result: String = data.chars().take(RESULT_MAX_CHARS).collect();
        job_log::Entity::update_many()
            .col_expr(Column::EndTime, Expr::value(end))
            .col_expr(Column::Duration, Expr::value(duration))
            .col_expr(Column::Status, Expr::value(status))
            .col_expr(Column::Result, Expr::value(result))
            .col_expr(
                Column::UpdateTime,
                Expr::value(yudao_framework::common::util::time::now()),
            )
            .filter(Column::Id.eq(id))
            .exec(&self.inner.db)
            .await?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Noop;

    impl JobHandler for Noop {
        fn name(&self) -> &'static str {
            "noopJob"
        }

        fn execute<'a>(
            &'a self,
            _param: Option<&'a str>,
        ) -> yudao_framework::security::BoxFuture<'a, yudao_framework::Result<String>> {
            Box::pin(async { Ok(String::new()) })
        }
    }

    fn model(id: i64, handler_name: &str) -> job::Model {
        let now = yudao_framework::common::util::time::now();
        job::Model {
            id,
            name: "t".into(),
            status: job_status::NORMAL,
            handler_name: handler_name.into(),
            handler_param: None,
            cron_expression: "0 0 3 * * ?".into(),
            retry_count: 0,
            retry_interval: 0,
            monitor_timeout: 0,
            creator: None,
            create_time: now,
            updater: None,
            update_time: now,
        }
    }

    #[test]
    fn cluster_rechecks_status_and_execution_parameters() {
        let planned = model(1, "noopJob");
        let mut current = planned.clone();
        assert!(matches_definition(&planned, &current, false));
        current.status = job_status::STOP;
        assert!(!matches_definition(&planned, &current, false));
        assert!(matches_definition(&planned, &current, true));
        current.handler_param = Some("changed".into());
        assert!(!matches_definition(&planned, &current, true));
        current = planned.clone();
        current.retry_count += 1;
        assert!(!matches_definition(&planned, &current, false));
        current = planned.clone();
        current.cron_expression = "0 0 4 * * ?".into();
        assert!(!matches_definition(&planned, &current, false));
    }

    /// 指向本机关闭端口的惰性连接池：建池不连库，每次查询都以连接错误失败。
    async fn unreachable_db() -> DatabaseConnection {
        let mut options = sea_orm::ConnectOptions::new("mysql://u:p@127.0.0.1:1/none");
        options
            .connect_lazy(true)
            .acquire_timeout(Duration::from_millis(500))
            .sqlx_logging(false);
        sea_orm::Database::connect(options).await.unwrap()
    }

    #[tokio::test]
    async fn read_failure_keeps_current_schedule() {
        let scheduler = JobScheduler::new(unreachable_db().await, vec![Arc::new(Noop)], None);
        assert!(scheduler.apply(7, Some(model(7, "noopJob")), Unknown::Schedule));
        assert_eq!(scheduler.scheduled_ids(), vec![7]);
        assert!(scheduler.reschedule(7).await.is_err());
        assert!(scheduler.sync_all().await.is_err());
        assert_eq!(scheduler.scheduled_ids(), vec![7], "读库失败不改动当前调度");
    }

    #[tokio::test]
    async fn apply_skips_stopped_deleted_and_bad_cron() {
        use Unknown::{Schedule, Skip};
        let scheduler = JobScheduler::new(unreachable_db().await, vec![Arc::new(Noop)], None);
        assert!(scheduler.apply(1, Some(model(1, "noopJob")), Schedule));
        let mut stopped = model(1, "noopJob");
        stopped.status = job_status::STOP;
        assert!(!scheduler.apply(1, Some(stopped), Schedule));
        // 处理器未注册：启动时跳过；「同步」与单个改动与 Java Quartz 一样照常调度，到点写失败日志
        assert!(!scheduler.apply(2, Some(model(2, "missingJob")), Skip));
        assert!(scheduler.apply(2, Some(model(2, "missingJob")), Schedule));
        assert!(scheduler.apply(5, Some(model(5, "noopJob")), Skip));
        let mut bad = model(3, "noopJob");
        bad.cron_expression = "bad".into();
        assert!(!scheduler.apply(3, Some(bad), Schedule));
        assert!(scheduler.apply(4, Some(model(4, "noopJob")), Schedule));
        assert!(!scheduler.apply(4, None, Schedule), "已删除");
        assert_eq!(scheduler.scheduled_ids(), vec![2, 5]);
    }
}
