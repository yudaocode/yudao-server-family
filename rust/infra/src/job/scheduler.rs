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
//!   日志中间件让写请求独立执行，客户端断开不取消已开始的写库。手动触发在协调锁内确认任务存在后排队，
//!   任务随后被删除（含「同步」发现库里已删）时，尚未开始执行的排队取消，已开始的不打断。
//! - 停机先停止触发，再等执行中的处理器结束，期限将至时取消，见 [`JobScheduler::stop`]。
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
use tokio::sync::watch;
use tokio::task::AbortHandle;
use yudao_framework::db::not_deleted;
use yudao_framework::job::{JobHandler, JobHandlers};

use super::cluster::{Claim, GRACE, Lease};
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
    /// 停机阶段，只前进不后退。
    phase: watch::Sender<Phase>,
    /// 每个排队或执行中的触发持有一个接收端，全部释放即没有在途执行。
    active: watch::Sender<()>,
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Phase {
    Running,
    /// 不再触发、不再开始新的尝试，执行中的处理器继续。
    Standby,
    /// 停机期限将至，取消执行中的处理器。
    Cancel,
}

/// 停机时取消处理器后，留给它退出与写执行日志的时间。
const CANCEL_GRACE: Duration = Duration::from_secs(3);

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

/// 现有计时器是否仍与库里的任务一致。
fn matches_definition(old: &job::Model, current: &job::Model) -> bool {
    current.status == job_status::NORMAL
        && old.handler_name == current.handler_name
        && old.handler_param == current.handler_param
        && old.cron_expression == current.cron_expression
        && old.retry_count == current.retry_count
        && old.retry_interval == current.retry_interval
}

/// 集群模式认领之后要执行的定义，`None` 表示跳过。此时水位已经记下，其它实例不会再执行这一次，因此
/// 自动触发只在任务已停用、换了处理器（执行锁不同）或改了 CRON（计划时刻作废）时跳过，其余改动取库里的
/// 最新值。手动触发沿用触发时读到的定义。
fn confirmed<'a>(
    planned: &'a job::Model,
    current: &'a job::Model,
    manual: bool,
) -> Option<&'a job::Model> {
    if manual {
        return Some(planned);
    }
    (current.status == job_status::NORMAL
        && current.handler_name == planned.handler_name
        && current.cron_expression == planned.cron_expression)
        .then_some(current)
}

/// 等到失去租约；本地模式没有租约，一直等待。
async fn lease_lost(lease: Option<&Lease>) {
    match lease {
        Some(lease) => lease.lost().await,
        None => std::future::pending().await,
    }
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
                phase: watch::Sender::new(Phase::Running),
                active: watch::Sender::new(()),
            }),
        }
    }

    /// 是否启用 Redis 集群调度。
    pub(crate) fn is_cluster(&self) -> bool {
        self.inner.cluster.is_some()
    }

    fn stopping(&self) -> bool {
        *self.inner.phase.borrow() >= Phase::Standby
    }

    /// 等到停机进入 `phase`。
    async fn reached(&self, phase: Phase) {
        // 发送端由自身持有，不会先关闭
        let _ = self
            .inner
            .phase
            .subscribe()
            .wait_for(|current| *current >= phase)
            .await;
    }

    /// 停机：立即停止触发，不再开始新的尝试（含排队的手动触发与失败重试），等执行中的处理器结束。
    /// 到 `deadline` 前 [`CANCEL_GRACE`] 仍未结束的取消，执行日志记失败并释放集群租约。对应 Java
    /// `wait-for-jobs-to-complete-on-shutdown: true`，等待时间受停机期限约束。
    pub async fn stop(&self, deadline: tokio::time::Instant) {
        self.inner.phase.send_replace(Phase::Standby);
        for (_, task) in self.tasks().drain() {
            task.handle.abort();
        }
        let cancel_at = deadline - CANCEL_GRACE;
        if tokio::time::timeout_at(cancel_at, self.inner.active.closed())
            .await
            .is_ok()
        {
            return;
        }
        tracing::warn!("[shutdown] 停机期限将至，取消执行中的定时任务");
        self.inner.phase.send_replace(Phase::Cancel);
        if tokio::time::timeout_at(deadline, self.inner.active.closed())
            .await
            .is_err()
        {
            tracing::warn!("[shutdown] 仍有定时任务未退出，不再等待");
        }
    }

    /// 在独立任务里执行一次触发，停机时由 [`Self::stop`] 等待。
    fn track(&self, run: impl Future<Output = ()> + Send + 'static) -> tokio::task::JoinHandle<()> {
        let active = self.inner.active.subscribe();
        tokio::spawn(async move {
            let _active = active;
            run.await;
        })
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
                    let this = Self { inner };
                    if this.stopping() {
                        break;
                    }
                    let _ = this.reconcile_all(Unknown::Refresh).await;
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
                    .is_some_and(|task| matches_definition(&task.model, &model))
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
        if self.stopping() {
            return false;
        }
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
        let Some(expression) = cron::parse(&model.cron_expression) else {
            // 管理接口不接受这样的表达式，只会来自直接写库；每秒一次的刷新不重复告警
            if unknown != Unknown::Refresh {
                tracing::warn!(id, cron = %model.cron_expression, "CRON 表达式不正确，跳过调度");
            }
            return false;
        };
        self.schedule(model, expression);
        true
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

    fn schedule(&self, model: job::Model, expression: croner::Cron) {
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
                        this.track(async move {
                            runner.dispatch(model, Some(at.timestamp()), None).await;
                        });
                    }
                } else {
                    let _ = this
                        .track(async move {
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
        self.track(async move {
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

    /// 执行一次触发：`planned` 是集群模式下自动触发的计划时刻（UTC 秒），`trigger` 是手动触发的排队。
    pub(super) async fn dispatch(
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
        let mut waited = false;
        let claimed = loop {
            if self.stopping()
                || trigger
                    .as_ref()
                    .is_some_and(|t| t.0.load(Ordering::SeqCst) == CANCELLED)
            {
                return;
            }
            let sent = tokio::time::Instant::now();
            match lease.claim(planned).await {
                Ok(Claim::Held) => break sent,
                Ok(Claim::Busy) if trigger.is_some() => {
                    tokio::time::sleep(Duration::from_millis(200)).await
                }
                // 本机时钟比 Redis 快：等 Redis 到点后只再认领一次，等待期间不持锁
                Ok(Claim::Early(wait)) if !waited && wait <= GRACE => {
                    waited = true;
                    tokio::time::sleep(wait).await;
                }
                Ok(claim @ (Claim::Early(_) | Claim::Expired)) => {
                    tracing::warn!(
                        id = model.id,
                        planned,
                        ?claim,
                        "本机与 Redis 的时间相差过大或触发过迟，跳过本次计划"
                    );
                    return;
                }
                Ok(Claim::Busy | Claim::Duplicate) => return,
                Err(error) => {
                    tracing::error!(id=model.id,%error,"集群任务认领失败");
                    return;
                }
            }
        };
        lease
            .run(claimed, async {
                // 取得租约后再普通读库，管理接口的事务不参与认领。
                let current = job::Entity::find_by_id(model.id)
                    .filter(not_deleted(job::Entity))
                    .one(&self.inner.db)
                    .await;
                match current {
                    Ok(current) => {
                        let model = current
                            .as_ref()
                            .and_then(|current| confirmed(&model, current, trigger.is_some()));
                        if let Some(model) = model {
                            self.execute(model, trigger.as_deref(), Some(&lease)).await;
                        } else {
                            let _ = self.reconcile_all(Unknown::Refresh).await;
                        }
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
            if self.stopping() {
                return;
            }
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
                self.invoke(handler_name, param, lease).await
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
                tokio::select! {
                    () = tokio::time::sleep(Duration::from_millis(retry_interval as u64)) => {}
                    () = self.reached(Phase::Standby) => return,
                    () = lease_lost(lease) => {
                        tracing::warn!(job_id, "失去租约，停止重试");
                        return;
                    }
                }
            }
            refire_count += 1;
        }
    }

    /// 执行处理器，panic 也记为失败。失去租约或停机期限将至时取消处理器，按失败返回原因。
    async fn invoke(
        &self,
        handler_name: &str,
        param: Option<&str>,
        lease: Option<&Lease>,
    ) -> Result<String, String> {
        let Some(handler) = self.inner.handlers.get(handler_name).cloned() else {
            return Err(format!(
                "NoSuchBeanDefinitionException: No bean named '{handler_name}' available"
            ));
        };
        let param = param.map(str::to_string);
        let mut running = tokio::task::JoinSet::new();
        let result = tokio::select! {
            // 先看取消：写日志期间已失去租约或到期的，不再启动处理器
            biased;
            () = lease_lost(lease) => Err("集群任务失去租约，取消执行".to_owned()),
            () = self.reached(Phase::Cancel) => Err("服务停止，取消执行".to_owned()),
            joined = async {
                running.spawn(async move { handler.execute(param.as_deref()).await });
                running.join_next().await.expect("已启动一个处理器")
            } => match joined {
                Ok(Ok(data)) => Ok(data),
                Ok(Err(error)) => Err(error.to_string()),
                Err(error) => Err(format!("执行异常：{error}")),
            },
        };
        // 取消后等处理器真正退出，再写日志、释放锁
        running.shutdown().await;
        result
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
        yudao_framework::db::insert_get_id(&self.inner.db, model).await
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
        assert!(matches_definition(&planned, &planned.clone()));
        let changed = |change: fn(&mut job::Model)| {
            let mut current = planned.clone();
            change(&mut current);
            assert!(!matches_definition(&planned, &current), "计时器要重建");
            assert_eq!(confirmed(&planned, &current, true), Some(&planned));
            confirmed(&planned, &current, false).cloned()
        };
        // 参数与重试次数的改动不丢本次触发，按最新值执行
        let current = changed(|job| job.handler_param = Some("changed".into()));
        assert_eq!(current.unwrap().handler_param.as_deref(), Some("changed"));
        assert_eq!(changed(|job| job.retry_count = 3).unwrap().retry_count, 3);
        // 停用、换处理器或改 CRON 后，这一次不再执行
        assert_eq!(changed(|job| job.status = job_status::STOP), None);
        assert_eq!(changed(|job| job.handler_name = "otherJob".into()), None);
        assert_eq!(
            changed(|job| job.cron_expression = "0 0 4 * * ?".into()),
            None
        );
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
