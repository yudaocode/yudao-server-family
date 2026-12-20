//! 单节点调度器，替代 Java Quartz（`SchedulerManager` + `JobHandlerInvoker`）。
//!
//! - 每个开启（NORMAL）的任务一个 tokio 任务：按 CRON 算出下次触发时间、睡到点、执行。
//!   错过的触发（执行超时、停机期间）不补跑，下次从当前时间重新计算。
//! - 同一处理器同一时刻只执行一次（对应 `@DisallowConcurrentExecution`），手动触发也排队。
//! - 失败后按 `retryCount`、`retryInterval`（毫秒）立即重试，每次执行写一条 `infra_job_log`，
//!   `execute_index` 从 1 递增。手动触发不重试（Java `triggerJob` 不带重试参数）。
//! - 调度状态只在内存：启动时从 `infra_job` 加载，管理接口改动后重新加载对应任务。没有集群协调，
//!   多实例部署会重复执行。
//! - 内存调度以数据库为准：启动、单个任务重新调度、「同步」都在同一把协调锁里先读库、再整体替换
//!   对应的调度，因此并发的修改、暂停、删除按读库先后收敛到最后一次读到的状态，旧调度不会复活。
//!   读库失败时不改动当前调度、返回错误，可再次操作或调用「同步」修复。
//! - 处理器未在本服务注册的开启任务：「同步」和单个任务的修改、开启与 Java 一样照常调度，到点写失败日志
//!   并按配置重试；**启动时**跳过并记警告。Java 启动时只恢复 Quartz 存储（`qrtz_*`）里已有的任务，全新的
//!   种子库没有 Quartz 数据，什么都不跑；而根 SQL 的 `infra_job` 里有四个开启的其它模块任务（如每 5 秒的
//!   `ai2IndexJob`），启动即全量调度会持续写失败日志。CRON 不可解析的一律跳过并记警告。

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use chrono::{TimeZone, Utc};
use sea_orm::sea_query::Expr;
use sea_orm::{ActiveValue::Set, ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter};
use tokio::task::AbortHandle;
use yudao_framework::db::not_deleted;
use yudao_framework::job::{JobHandler, JobHandlers};

use super::cron;
use crate::entity::{job, job_log};

/// Java `JobStatusEnum`（`INIT = 0` 只在 Java 创建过程中短暂出现，这里不用）。
pub(crate) mod job_status {
    pub(crate) const NORMAL: i16 = 1;
    pub(crate) const STOP: i16 = 2;
}

/// Java `JobLogStatusEnum`。
mod log_status {
    pub(super) const RUNNING: i16 = 0;
    pub(super) const SUCCESS: i16 = 1;
    pub(super) const FAILURE: i16 = 2;
}

/// `infra_job_log.result` 的列宽。
const RESULT_MAX_CHARS: usize = 4000;

/// 处理器未注册的开启任务怎么处理：启动时跳过，「同步」与单个任务改动时照常调度。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Unknown {
    Skip,
    Schedule,
}

/// 调度器句柄，可廉价克隆。
#[derive(Clone)]
pub struct JobScheduler {
    inner: Arc<Inner>,
}

struct Inner {
    db: DatabaseConnection,
    handlers: HashMap<String, Arc<dyn JobHandler>>,
    tasks: Mutex<HashMap<i64, AbortHandle>>,
    locks: Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>,
    /// 读库与改调度表的协调锁。
    reconcile: tokio::sync::Mutex<()>,
}

impl JobScheduler {
    pub(crate) fn new(db: DatabaseConnection, handlers: JobHandlers) -> Self {
        let handlers = handlers
            .into_iter()
            .map(|handler| (handler.name().to_string(), handler))
            .collect();
        Self {
            inner: Arc::new(Inner {
                db,
                handlers,
                tasks: Mutex::new(HashMap::new()),
                locks: Mutex::new(HashMap::new()),
                reconcile: tokio::sync::Mutex::new(()),
            }),
        }
    }

    /// 处理器是否已注册（对应 Java 按 Bean 名查找 `JobHandler`）。
    pub(crate) fn has_handler(&self, name: &str) -> bool {
        self.inner.handlers.contains_key(name)
    }

    /// 启动时加载 `infra_job` 里开启且处理器已注册的任务，返回调度的任务数。
    pub async fn start(&self) -> yudao_framework::Result<usize> {
        let count = self.reconcile_all(Unknown::Skip).await?;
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
        let mut count = 0;
        for model in jobs {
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
            if unknown == Unknown::Skip {
                tracing::warn!(id, handler = %model.handler_name, "定时任务的处理器未注册，启动时跳过；「同步」后按 Java 调度");
                return false;
            }
            tracing::warn!(id, handler = %model.handler_name, "定时任务的处理器未注册，到点将写失败日志");
        }
        self.schedule(model)
    }

    fn tasks(&self) -> std::sync::MutexGuard<'_, HashMap<i64, AbortHandle>> {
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
            handle.abort();
        }
    }

    fn schedule(&self, model: job::Model) -> bool {
        let Some(expression) = cron::parse(&model.cron_expression) else {
            tracing::warn!(id = model.id, cron = %model.cron_expression, "CRON 表达式不正确，跳过调度");
            return false;
        };
        let id = model.id;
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
                let _ = tokio::spawn(async move {
                    runner
                        .execute(
                            model.id,
                            &model.handler_name,
                            model.handler_param.as_deref(),
                            model.retry_count,
                            model.retry_interval,
                        )
                        .await;
                })
                .await;
            }
        });
        if let Some(old) = self.tasks().insert(id, handle.abort_handle()) {
            old.abort();
        }
        true
    }

    /// 立即执行一次，不重试，对应 Java `SchedulerManager#triggerJob`。异步执行，调用方不等待结果。
    pub(crate) fn trigger(&self, model: &job::Model) {
        let runner = self.clone();
        let model = model.clone();
        tokio::spawn(async move {
            runner
                .execute(
                    model.id,
                    &model.handler_name,
                    model.handler_param.as_deref(),
                    0,
                    0,
                )
                .await;
        });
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

    /// 对应 `JobHandlerInvoker#executeInternal` 与 `handleException`。
    pub(crate) async fn execute(
        &self,
        job_id: i64,
        handler_name: &str,
        param: Option<&str>,
        retry_count: i32,
        retry_interval: i32,
    ) {
        let lock = self.lock_for(handler_name);
        let _guard = lock.lock().await;
        let mut refire_count = 0;
        loop {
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
            let result = self.invoke(handler_name, param).await;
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
        match tokio::spawn(async move { handler.execute(param.as_deref()).await }).await {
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
            status: Set(log_status::RUNNING),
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
            log_status::SUCCESS
        } else {
            log_status::FAILURE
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
        let scheduler = JobScheduler::new(unreachable_db().await, vec![Arc::new(Noop)]);
        assert!(scheduler.apply(7, Some(model(7, "noopJob")), Unknown::Schedule));
        assert_eq!(scheduler.scheduled_ids(), vec![7]);
        assert!(scheduler.reschedule(7).await.is_err());
        assert!(scheduler.sync_all().await.is_err());
        assert_eq!(scheduler.scheduled_ids(), vec![7], "读库失败不改动当前调度");
    }

    #[tokio::test]
    async fn apply_skips_stopped_deleted_and_bad_cron() {
        use Unknown::{Schedule, Skip};
        let scheduler = JobScheduler::new(unreachable_db().await, vec![Arc::new(Noop)]);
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
