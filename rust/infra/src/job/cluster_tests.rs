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
async fn early_plan_waits_for_redis_and_expired_plan_is_skipped() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let model = fixture.job(0).await;
    let now = fixture.now().await;

    // 过期与尚早超过窗口的都立即跳过
    let begin = Instant::now();
    for planned in [now - 7, now + 30] {
        fixture
            .scheduler
            .dispatch(model.clone(), Some(planned), None)
            .await;
    }
    assert!(begin.elapsed() < Duration::from_secs(1));
    assert_eq!(fixture.runs(), 0);

    // 本机比 Redis 快 2 秒：等 Redis 到点后执行一次，等待期间不占执行锁
    let planned = fixture.now().await + 2;
    let waiting = fixture
        .scheduler
        .dispatch(model.clone(), Some(planned), None);
    let observe = async {
        tokio::time::sleep(Duration::from_millis(500)).await;
        assert_eq!(fixture.command::<i64>(&["EXISTS", LOCK]).await, 0);
        assert_eq!(fixture.runs(), 0);
    };
    tokio::join!(waiting, observe);
    assert!(fixture.now().await >= planned);
    assert_eq!(fixture.runs(), 1);

    // 时钟正常的另一实例再来认领同一计划
    fixture
        .scheduler
        .dispatch(model.clone(), Some(planned), None)
        .await;
    assert_eq!(fixture.runs(), 1);
    assert_single_log(&fixture.logs(model.id).await, SUCCESS, "done");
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
    fixture
        .scheduler
        .dispatch(stale.clone(), Some(planned), None)
        .await;
    let logs = fixture.logs(stale.id).await;
    assert_single_log(&logs, SUCCESS, "done");
    assert_eq!(logs[0].handler_param.as_deref(), Some("5"));

    // CRON 改了，旧计划时刻作废
    update(save(5, "0 0 4 * * ?")).await.unwrap();
    fixture
        .scheduler
        .dispatch(stale.clone(), Some(planned + 1), None)
        .await;
    assert_eq!(fixture.runs(), 1);
    let last = format!("job:{{{HANDLER}}}:{}:last", stale.id);
    assert_eq!(
        fixture.command::<i64>(&["GET", &last]).await,
        planned + 1,
        "第二次已经认领，是复核后跳过的"
    );
    fixture.clean().await;
}

#[tokio::test]
#[ignore = "需要 YUDAO_TEST_DATABASE_URL/YUDAO_TEST_REDIS_URL 指向专用库与 Redis"]
async fn lost_lock_cancels_handler_and_closes_log() {
    let _serial = SERIAL.lock().await;
    let fixture = Fixture::new(true).await;
    let model = fixture.job(60_000).await;
    let planned = fixture.now().await;
    let run = fixture
        .scheduler
        .dispatch(model.clone(), Some(planned), None);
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
    let model = fixture.job(14_000).await;
    let planned = fixture.now().await;
    let run = fixture
        .scheduler
        .dispatch(model.clone(), Some(planned), None);
    let stall = async {
        fixture.started().await;
        // 覆盖第 10 秒的首次续租，停顿长于客户端 500 毫秒的响应超时
        tokio::time::sleep(Duration::from_millis(9_000)).await;
        fixture
            .command::<String>(&["CLIENT", "PAUSE", "2500", "ALL"])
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
