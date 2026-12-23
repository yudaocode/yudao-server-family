//! 集群认领、续租、停机与并发创建，连接 `YUDAO_TEST_DATABASE_URL`、`YUDAO_TEST_REDIS_URL` 指向的专用库与
//! Redis。用例会删除执行锁、暂停 Redis，因此串行执行，不要指向共享实例。

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use sea_orm::{ColumnTrait, DatabaseConnection, EntityTrait, QueryFilter, QueryOrder};
use tokio::sync::{Mutex, Notify};
use tokio::time::{Instant, timeout};
use yudao_framework::job::JobHandler;
use yudao_framework::redis::RedisConnection;
use yudao_framework::security::BoxFuture;

use super::dto::JobSaveReqVo;
use super::scheduler::JobScheduler;
use super::service::{create_job, get_job, update_job};
use crate::entity::{job, job_log};
use crate::enums::error_code::JOB_HANDLER_EXISTS;
use crate::enums::job_log_status::{FAILURE, SUCCESS};

const HANDLER: &str = "rustItClusterJob";
const OTHER_HANDLER: &str = "rustItClusterOtherJob";
const LOCK: &str = "job:{rustItClusterJob}:lock";

static SERIAL: Mutex<()> = Mutex::const_new(());

/// 按参数给的毫秒数睡眠，记录开始与完成的次数。
struct Probe {
    name: &'static str,
    started: Notify,
    runs: AtomicUsize,
    finished: AtomicUsize,
}

impl JobHandler for Probe {
    fn name(&self) -> &'static str {
        self.name
    }

    fn execute<'a>(
        &'a self,
        param: Option<&'a str>,
    ) -> BoxFuture<'a, yudao_framework::Result<String>> {
        Box::pin(async move {
            self.runs.fetch_add(1, Ordering::SeqCst);
            self.started.notify_one();
            let hold = param.and_then(|text| text.parse().ok()).unwrap_or(0);
            tokio::time::sleep(Duration::from_millis(hold)).await;
            self.finished.fetch_add(1, Ordering::SeqCst);
            Ok("done".to_owned())
        })
    }
}

fn probe(name: &'static str) -> Arc<Probe> {
    Arc::new(Probe {
        name,
        started: Notify::new(),
        runs: AtomicUsize::new(0),
        finished: AtomicUsize::new(0),
    })
}

struct Fixture {
    db: DatabaseConnection,
    redis: RedisConnection,
    probe: Arc<Probe>,
    scheduler: JobScheduler,
}

fn request(handler: &str, hold: u64) -> JobSaveReqVo {
    JobSaveReqVo {
        id: None,
        name: Some("rust-it 集群".to_owned()),
        handler_name: Some(handler.to_owned()),
        handler_param: Some(hold.to_string()),
        cron_expression: Some("0 0 3 * * ?".to_owned()),
        retry_count: Some(2),
        retry_interval: Some(0),
        monitor_timeout: None,
    }
}

impl Fixture {
    async fn new(cluster: bool) -> Self {
        let url = |name: &str| std::env::var(name).unwrap_or_else(|_| panic!("未设置 {name}"));
        let db = yudao_framework::db::connect(&url("YUDAO_TEST_DATABASE_URL"))
            .await
            .unwrap();
        let redis = yudao_framework::redis::connect(&url("YUDAO_TEST_REDIS_URL"))
            .await
            .unwrap();
        let probe = probe(HANDLER);
        let scheduler = JobScheduler::new(
            db.clone(),
            vec![probe.clone(), self::probe(OTHER_HANDLER)],
            cluster.then(|| redis.clone()),
        );
        let this = Self {
            db,
            redis,
            probe,
            scheduler,
        };
        this.clean().await;
        this
    }

    async fn clean(&self) {
        job::Entity::delete_many()
            .filter(job::Column::HandlerName.is_in([HANDLER, OTHER_HANDLER]))
            .exec(&self.db)
            .await
            .unwrap();
        job_log::Entity::delete_many()
            .filter(job_log::Column::HandlerName.eq(HANDLER))
            .exec(&self.db)
            .await
            .unwrap();
        self.command::<i64>(&["DEL", LOCK]).await;
    }

    async fn command<T: redis::FromRedisValue>(&self, args: &[&str]) -> T {
        redis::cmd(args[0])
            .arg(&args[1..])
            .query_async(&mut self.redis.clone())
            .await
            .unwrap()
    }

    async fn now(&self) -> i64 {
        self.command::<(i64, i64)>(&["TIME"]).await.0
    }

    /// 建一个处理器睡眠 `hold` 毫秒的任务。
    async fn job(&self, hold: u64) -> job::Model {
        let id = create_job(&self.db, &self.scheduler, None, request(HANDLER, hold))
            .await
            .unwrap();
        get_job(&self.db, id).await.unwrap().unwrap()
    }

    async fn logs(&self, id: i64) -> Vec<job_log::Model> {
        job_log::Entity::find()
            .filter(job_log::Column::JobId.eq(id))
            .order_by_asc(job_log::Column::Id)
            .all(&self.db)
            .await
            .unwrap()
    }

    fn runs(&self) -> usize {
        self.probe.runs.load(Ordering::SeqCst)
    }

    async fn started(&self) {
        timeout(Duration::from_secs(5), self.probe.started.notified())
            .await
            .expect("处理器没有开始执行");
    }
}

/// 只有一条已结束的日志，状态与结果如给定。
fn assert_single_log(logs: &[job_log::Model], status: i16, result: &str) {
    assert_eq!(logs.len(), 1, "{logs:?}");
    assert_eq!(logs[0].status, status, "{logs:?}");
    assert_eq!(logs[0].result.as_deref(), Some(result));
    assert!(logs[0].end_time.is_some());
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn early_plan_waits_for_redis_and_late_plan_runs_once() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let model = fixture.job(0).await;
    let last = format!("job:{{{HANDLER}}}:{}:last", model.id);
    let run = |planned| fixture.scheduler.dispatch(model.clone(), planned);

    // 早于 Redis 时间超过窗口的立即跳过
    let begin = Instant::now();
    run(fixture.now().await + 30).await;
    assert!(begin.elapsed() < Duration::from_secs(1));
    assert_eq!(fixture.runs(), 0);

    // 晚 7 秒的照常执行，水位是计划时刻；另一实例再来认领同一计划时不再执行
    let planned = fixture.now().await - 7;
    run(planned).await;
    run(planned).await;
    assert_eq!(fixture.runs(), 1);
    assert_eq!(fixture.command::<i64>(&["GET", &last]).await, planned);

    // 晚一分钟以上的视为现在触发，其间的计划一并作废
    fixture.command::<i64>(&["DEL", &last]).await;
    let now = fixture.now().await;
    run(now - 60).await;
    run(now - 30).await;
    assert_eq!(fixture.runs(), 2);
    assert!(fixture.command::<i64>(&["GET", &last]).await >= now);

    // 本机比 Redis 快 2 秒：等 Redis 到点后执行一次，等待期间不占执行锁
    let planned = fixture.now().await + 2;
    let observe = async {
        tokio::time::sleep(Duration::from_millis(500)).await;
        assert_eq!(fixture.command::<i64>(&["EXISTS", LOCK]).await, 0);
        assert_eq!(fixture.runs(), 2);
    };
    tokio::join!(run(planned), observe);
    assert!(fixture.now().await >= planned);
    assert_eq!(fixture.runs(), 3);

    // 时钟正常的另一实例再来认领同一计划
    run(planned).await;
    assert_eq!(fixture.runs(), 3);
    let logs = fixture.logs(model.id).await;
    assert_eq!(logs.len(), 3, "{logs:?}");
    for log in &logs {
        assert_single_log(std::slice::from_ref(log), SUCCESS, "done");
    }
    fixture.clean().await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn changed_parameters_do_not_lose_the_claimed_plan() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let stale = fixture.job(0).await;
    let save = |hold, cron: &str| JobSaveReqVo {
        id: Some(stale.id),
        cron_expression: Some(cron.to_owned()),
        ..request(HANDLER, hold)
    };
    let update = |req| update_job(&fixture.db, &fixture.scheduler, None, req);

    // 计时器还是旧定义，库里的参数已经改了：本次照常执行，用新参数
    update(save(5, "0 0 3 * * ?")).await.unwrap();
    let planned = fixture.now().await;
    fixture.scheduler.dispatch(stale.clone(), planned).await;
    let logs = fixture.logs(stale.id).await;
    assert_single_log(&logs, SUCCESS, "done");
    assert_eq!(logs[0].handler_param.as_deref(), Some("5"));

    // CRON 改了，旧计划时刻作废
    update(save(5, "0 0 4 * * ?")).await.unwrap();
    let rejected = fixture.scheduler.dispatch(stale.clone(), planned + 1);
    assert!(
        timeout(Duration::from_millis(2_500), rejected)
            .await
            .is_err(),
        "没有执行，每秒再认领，等计时器被替换"
    );
    assert_eq!(fixture.runs(), 1);
    let last = format!("job:{{{HANDLER}}}:{}:last", stale.id);
    assert_eq!(
        fixture.command::<i64>(&["GET", &last]).await,
        planned,
        "没有执行的计划不记水位"
    );
    assert_eq!(fixture.command::<i64>(&["EXISTS", LOCK]).await, 0);
    fixture.clean().await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn lost_lock_cancels_handler_and_closes_log() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let model = fixture.job(60_000).await;
    let planned = fixture.now().await;
    let run = fixture.scheduler.dispatch(model.clone(), planned);
    let steal = async {
        fixture.started().await;
        fixture
            .command::<String>(&["SET", LOCK, "other-owner"])
            .await;
    };
    timeout(Duration::from_secs(15), async { tokio::join!(run, steal) })
        .await
        .expect("失去租约后应结束执行");
    assert_eq!(fixture.runs(), 1, "失锁后不重试");
    assert_eq!(fixture.probe.finished.load(Ordering::SeqCst), 0);
    assert_single_log(
        &fixture.logs(model.id).await,
        FAILURE,
        "集群任务失去租约，取消执行",
    );
    assert_eq!(
        fixture.command::<String>(&["GET", LOCK]).await,
        "other-owner",
        "不能删除其它实例的锁"
    );
    fixture.clean().await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn brief_redis_stall_keeps_job_running() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let model = fixture.job(16_000).await;
    let planned = fixture.now().await;
    let run = fixture.scheduler.dispatch(model.clone(), planned);
    let stall = async {
        fixture.started().await;
        // 覆盖第 10 秒的首次续租，停顿长于客户端 3 秒的响应超时
        tokio::time::sleep(Duration::from_millis(9_000)).await;
        fixture
            .command::<String>(&["CLIENT", "PAUSE", "5000", "ALL"])
            .await;
    };
    tokio::join!(run, stall);
    assert_eq!(fixture.probe.finished.load(Ordering::SeqCst), 1);
    assert_single_log(&fixture.logs(model.id).await, SUCCESS, "done");
    assert_eq!(fixture.command::<i64>(&["EXISTS", LOCK]).await, 0);
    fixture.clean().await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn stop_waits_for_running_job_then_cancels_at_deadline() {
    let _serial = SERIAL.lock().await;
    for cluster in [false, true] {
        // 期限内能完成的照常完成，排队的手动触发不再开始
        let fixture = Fixture::new(cluster).await;
        let model = fixture.job(1_500).await;
        fixture.scheduler.trigger(model.id).await.unwrap();
        fixture.started().await;
        fixture.scheduler.trigger(model.id).await.unwrap();
        let begin = Instant::now();
        fixture
            .scheduler
            .stop(begin + Duration::from_secs(20))
            .await;
        assert!(begin.elapsed() < Duration::from_secs(5));
        assert_single_log(&fixture.logs(model.id).await, SUCCESS, "done");
        assert!(fixture.scheduler.scheduled_ids().is_empty());
        fixture.scheduler.sync_all().await.unwrap();
        assert!(
            fixture.scheduler.scheduled_ids().is_empty(),
            "停机后不再登记调度"
        );

        // 超过期限的取消，写失败日志并释放租约
        let fixture = Fixture::new(cluster).await;
        let model = fixture.job(60_000).await;
        fixture.scheduler.trigger(model.id).await.unwrap();
        fixture.started().await;
        let deadline = Instant::now() + Duration::from_secs(4);
        fixture.scheduler.stop(deadline).await;
        assert!(Instant::now() < deadline);
        assert_eq!(fixture.probe.finished.load(Ordering::SeqCst), 0);
        assert_single_log(&fixture.logs(model.id).await, FAILURE, "服务停止，取消执行");
        assert_eq!(fixture.command::<i64>(&["EXISTS", LOCK]).await, 0);
        fixture.clean().await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn instances_cannot_save_the_same_handler_twice() {
    let _serial = SERIAL.lock().await;
    let first = Fixture::new(true).await;
    let second = Fixture::new(true).await;
    let one_exists = |results: [yudao_framework::Result<()>; 2]| {
        assert_eq!(results.iter().filter(|r| r.is_ok()).count(), 1);
        assert!(results.iter().any(|result| matches!(
            result,
            Err(yudao_framework::Error::Service { code, .. }) if *code == JOB_HANDLER_EXISTS.code
        )));
    };
    for _ in 0..10 {
        first.clean().await;
        let create = |fixture: &Fixture| {
            let (db, scheduler) = (fixture.db.clone(), fixture.scheduler.clone());
            tokio::spawn(async move {
                create_job(&db, &scheduler, None, request(HANDLER, 0))
                    .await
                    .map(drop)
            })
        };
        let (a, b) = tokio::join!(create(&first), create(&second));
        one_exists([a.unwrap(), b.unwrap()]);

        // 一边把其它任务改成新名字，一边创建同名任务
        first.clean().await;
        let id = create_job(&first.db, &first.scheduler, None, request(OTHER_HANDLER, 0))
            .await
            .unwrap();
        let rename = JobSaveReqVo {
            id: Some(id),
            ..request(HANDLER, 0)
        };
        let (db, scheduler) = (first.db.clone(), first.scheduler.clone());
        let renamed = tokio::spawn(async move { update_job(&db, &scheduler, None, rename).await });
        let (a, b) = tokio::join!(renamed, create(&second));
        one_exists([a.unwrap(), b.unwrap()]);
    }
    first.clean().await;
}

/// 在 `offsets` 给出的各秒各触发一次的 CRON 与第一次的时刻（UTC 秒），至少留 3 秒准备。各次都在同一分钟内。
async fn upcoming(offsets: &[u32]) -> (String, i64) {
    use chrono::{Datelike, TimeDelta, Timelike, Utc};
    let zone = yudao_framework::common::util::time::time_zone();
    loop {
        let first = (Utc::now() + TimeDelta::seconds(4)).with_timezone(&zone);
        if first.second() + offsets.iter().max().unwrap() < 60 {
            let seconds: Vec<String> = offsets
                .iter()
                .map(|offset| (first.second() + offset).to_string())
                .collect();
            let cron = format!(
                "{} {} {} {} {} ? {}",
                seconds.join(","),
                first.minute(),
                first.hour(),
                first.day(),
                first.month(),
                first.year()
            );
            return (cron, first.timestamp());
        }
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
}

/// 睡到 `second`（UTC 秒）之后 `millis` 毫秒。
async fn sleep_past(second: i64, millis: i64) {
    let left = second * 1000 + millis - chrono::Utc::now().timestamp_millis();
    tokio::time::sleep(Duration::from_millis(left.max(0) as u64)).await;
}

/// 两种模式各一份。集群模式另起一个实例，两个实例共用一个处理器，因此次数是合计。
struct Pair {
    fixture: Fixture,
    peer: Option<JobScheduler>,
}

impl Pair {
    async fn new(cluster: bool) -> Self {
        let fixture = Fixture::new(cluster).await;
        let peer = cluster.then(|| {
            JobScheduler::new(
                fixture.db.clone(),
                vec![fixture.probe.clone()],
                Some(fixture.redis.clone()),
            )
        });
        if let Some(peer) = &peer {
            fixture.scheduler.start().await.unwrap();
            peer.start().await.unwrap();
        }
        Self { fixture, peer }
    }

    async fn job(&self, hold: u64, cron: &str) -> i64 {
        let request = JobSaveReqVo {
            cron_expression: Some(cron.to_owned()),
            ..request(HANDLER, hold)
        };
        create_job(&self.fixture.db, &self.fixture.scheduler, None, request)
            .await
            .unwrap()
    }

    async fn status(&self, id: i64, status: i16) {
        let (db, scheduler) = (&self.fixture.db, &self.fixture.scheduler);
        super::service::update_job_status(db, scheduler, None, id, status.into())
            .await
            .unwrap();
    }

    async fn delete(&self, id: i64) {
        super::service::delete_job(&self.fixture.db, &self.fixture.scheduler, None, id)
            .await
            .unwrap();
    }

    /// 等到恰好执行完 `count` 次，再确认没有多执行。
    async fn settled(&self, id: i64, count: usize) {
        let deadline = Instant::now() + Duration::from_secs(15);
        loop {
            let logs = self.fixture.logs(id).await;
            let finished = logs.iter().filter(|log| log.end_time.is_some()).count();
            if finished >= count {
                break;
            }
            assert!(Instant::now() < deadline, "应执行 {count} 次：{logs:?}");
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        tokio::time::sleep(Duration::from_millis(1_200)).await;
        let logs = self.fixture.logs(id).await;
        assert_eq!(logs.len(), count, "{logs:?}");
        assert!(logs.iter().all(|log| log.status == SUCCESS), "{logs:?}");
        for pair in logs.windows(2) {
            assert!(Some(pair[1].begin_time) >= pair[0].end_time, "{logs:?}");
        }
    }

    async fn close(self) {
        let deadline = Instant::now() + Duration::from_secs(10);
        self.fixture.scheduler.stop(deadline).await;
        if let Some(peer) = self.peer {
            peer.stop(deadline).await;
        }
        self.fixture.clean().await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn fire_due_while_busy_runs_after_current_execution() {
    let _serial = SERIAL.lock().await;
    for cluster in [false, true] {
        let pair = Pair::new(cluster).await;
        let (cron, first) = upcoming(&[0, 1]).await;
        let id = pair.job(1_500, &cron).await;
        pair.settled(id, 2).await;
        if cluster {
            let last = format!("job:{{{HANDLER}}}:{id}:last");
            assert_eq!(
                pair.fixture.command::<i64>(&["GET", &last]).await,
                first + 1
            );
        }
        pair.close().await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn fire_due_while_paused_runs_on_resume_unless_deleted() {
    use crate::enums::job_status::{NORMAL, STOP};
    let _serial = SERIAL.lock().await;
    for cluster in [false, true] {
        // 空闲时暂停、执行中暂停
        for offsets in [&[0][..], &[0, 1][..]] {
            let pair = Pair::new(cluster).await;
            let (cron, first) = upcoming(offsets).await;
            let id = pair.job(1_500, &cron).await;
            let ran = offsets.len() - 1;
            if ran == 1 {
                pair.fixture.started().await;
            }
            pair.status(id, STOP).await;
            sleep_past(first, 3_000).await;
            pair.settled(id, ran).await;
            pair.status(id, NORMAL).await;
            pair.settled(id, ran + 1).await;
            pair.close().await;
        }

        // 暂停期间「同步」从当前时间重新计算，恢复后不补（集群的其它实例仍保留原计划，见 DIFF.md）
        if !cluster {
            let pair = Pair::new(cluster).await;
            let (cron, first) = upcoming(&[0]).await;
            let id = pair.job(0, &cron).await;
            pair.status(id, STOP).await;
            sleep_past(first, 1_500).await;
            pair.fixture.scheduler.sync_all().await.unwrap();
            pair.status(id, NORMAL).await;
            pair.settled(id, 0).await;
            pair.close().await;
        }

        // 执行中删除：执行中的写完日志，之后到点的不再执行
        let pair = Pair::new(cluster).await;
        let (cron, first) = upcoming(&[0, 1]).await;
        let id = pair.job(1_500, &cron).await;
        pair.fixture.started().await;
        pair.delete(id).await;
        sleep_past(first, 3_000).await;
        pair.settled(id, 1).await;
        pair.close().await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn queued_trigger_is_held_by_pause() {
    use crate::enums::job_status::{NORMAL, STOP};
    let _serial = SERIAL.lock().await;
    for (cluster, delete) in [(false, false), (false, true), (true, false), (true, true)] {
        let pair = Pair::new(cluster).await;
        let id = pair.job(1_000, "0 0 3 1 1 ? 2099").await;
        let trigger = || pair.fixture.scheduler.trigger(id);
        trigger().await.unwrap();
        pair.fixture.started().await;
        // 排队的随暂停保留，暂停后提交的照常执行
        trigger().await.unwrap();
        pair.status(id, STOP).await;
        trigger().await.unwrap();
        pair.settled(id, 2).await;
        pair.status(id, NORMAL).await;
        pair.settled(id, 3).await;

        // 保留的排队随删除取消，停机也不等它
        trigger().await.unwrap();
        tokio::time::sleep(Duration::from_millis(500)).await;
        trigger().await.unwrap();
        pair.status(id, STOP).await;
        pair.settled(id, 4).await;
        if delete {
            pair.delete(id).await;
            pair.settled(id, 4).await;
        }
        let begin = Instant::now();
        pair.close().await;
        assert!(begin.elapsed() < Duration::from_secs(5));
    }
}

/// 返回 `length` 个字符，`None` 时每次都失败。
struct Returning {
    length: Option<usize>,
    runs: AtomicUsize,
}

impl JobHandler for Returning {
    fn name(&self) -> &'static str {
        HANDLER
    }

    fn execute<'a>(
        &'a self,
        _param: Option<&'a str>,
    ) -> BoxFuture<'a, yudao_framework::Result<String>> {
        Box::pin(async move {
            self.runs.fetch_add(1, Ordering::SeqCst);
            self.length
                .map(|length| "长".repeat(length))
                .ok_or_else(|| yudao_framework::Error::internal("每次都失败"))
        })
    }
}

/// `execute_index` 在 MySQL 是 `tinyint`：第 128 次起日志建不出来，不再调用处理器。结果超过列宽时写不进去，日志停在
/// 运行中。
#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn attempts_without_log_do_not_run_handler() {
    use crate::enums::job_log_status::RUNNING;
    let _serial = SERIAL.lock().await;
    for cluster in [false, true] {
        for length in [None, Some(4_000), Some(4_001)] {
            let fixture = Fixture::new(cluster).await;
            let handler = Arc::new(Returning {
                length,
                runs: AtomicUsize::new(0),
            });
            let scheduler = JobScheduler::new(
                fixture.db.clone(),
                vec![handler.clone()],
                cluster.then(|| fixture.redis.clone()),
            );
            let (cron, _) = upcoming(&[0]).await;
            let request = JobSaveReqVo {
                cron_expression: Some(cron),
                retry_count: Some(130),
                ..request(HANDLER, 0)
            };
            let id = create_job(&fixture.db, &scheduler, None, request)
                .await
                .unwrap();
            let idle = async {
                let mut seen = 0;
                loop {
                    tokio::time::sleep(Duration::from_secs(3)).await;
                    let runs = handler.runs.load(Ordering::SeqCst);
                    if runs > 0 && runs == seen {
                        break runs;
                    }
                    seen = runs;
                }
            };
            let runs = timeout(Duration::from_secs(60), idle)
                .await
                .expect("应执行完");
            let logs = fixture.logs(id).await;
            assert_eq!(logs.len(), runs, "{length:?}");
            match length {
                None => {
                    let mysql = fixture.db.get_database_backend() == sea_orm::DbBackend::MySql;
                    assert_eq!(runs, if mysql { 127 } else { 131 });
                    assert_eq!(usize::try_from(logs[runs - 1].execute_index), Ok(runs));
                    assert!(logs.iter().all(|log| log.status == FAILURE));
                }
                Some(4_000) => assert_single_log(&logs, SUCCESS, &"长".repeat(4_000)),
                Some(_) => {
                    assert_eq!(runs, 1, "写不进日志不算执行失败，不重试");
                    assert_eq!((logs[0].status, logs[0].end_time), (RUNNING, None));
                }
            }
            scheduler
                .stop(Instant::now() + Duration::from_secs(10))
                .await;
            fixture.clean().await;
        }
    }
}
