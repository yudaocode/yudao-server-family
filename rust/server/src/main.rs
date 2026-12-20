use std::process::ExitCode;
use std::time::{Duration, Instant};

use tokio::net::TcpListener;
use tracing_subscriber::EnvFilter;
use yudao_framework::config::{DEFAULT_LOG_LEVEL, LOG_LEVEL_ENV};
use yudao_server::config::Config;

fn main() -> ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_env(LOG_LEVEL_ENV)
                .unwrap_or_else(|_| EnvFilter::new(DEFAULT_LOG_LEVEL)),
        )
        // 输出到文件或管道时不带颜色控制符，便于脚本解析（如 E2E 从日志读取实际监听端口）
        .with_ansi(std::io::IsTerminal::is_terminal(&std::io::stdout()))
        .init();
    // 与 `#[tokio::main]` 相同的运行时；手动建出来是为了停机时限定它的退出时间
    let runtime = match tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
    {
        Ok(runtime) => runtime,
        Err(error) => {
            tracing::error!(%error, "启动失败");
            return ExitCode::FAILURE;
        }
    };
    let mut deadline = None;
    let code = match runtime.block_on(run(&mut deadline)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            tracing::error!(%error, "启动失败");
            ExitCode::FAILURE
        }
    };
    shutdown_runtime(runtime, deadline);
    code
}

/// 关闭运行时。收到过停机信号（`deadline` 有值）时与 HTTP 排空共用同一期限：期限内结束的
/// `spawn_blocking` 任务照常跑完，到期仍在运行的不再等待，随进程退出结束。没有停机信号时（启动
/// 失败等）照常等全部任务结束。
fn shutdown_runtime(runtime: tokio::runtime::Runtime, deadline: Option<Instant>) {
    let Some(deadline) = deadline else {
        drop(runtime);
        return;
    };
    runtime.shutdown_timeout(deadline.saturating_duration_since(Instant::now()));
    if Instant::now() >= deadline {
        tracing::warn!("[shutdown] 停机期限已到，未结束的后台任务随进程退出");
    }
}

/// `deadline`：收到停机信号时写入本次停机的截止时间（信号后 `SHUTDOWN_GRACE_PERIOD`）。
async fn run(deadline: &mut Option<Instant>) -> Result<(), Box<dyn std::error::Error>> {
    let config = Config::from_env()?;
    if let Some(name) = &config.runtime.time_zone {
        let zone = name
            .parse()
            .map_err(|_| format!("时区 {name:?} 不是合法的 IANA 时区名"))?;
        yudao_framework::common::util::time::init_time_zone(zone);
    }
    tracing::info!(time_zone = %yudao_framework::common::util::time::time_zone(), "时区");
    let db = yudao_framework::db::connect(&config.runtime.database_url).await?;
    yudao_server::check_schema(&db).await?;
    tracing::info!("数据库表结构检查通过");
    let redis = yudao_framework::redis::connect(&config.runtime.redis_url).await?;
    tracing::info!("Redis 已连接");

    let ctx = yudao_module_system::Ctx::new(db, redis, config.system)?;
    let options = yudao_server::AppOptions {
        access_log_enable: config.access_log_enable,
        websocket: config.websocket,
        sse: config.sse,
        database_url: Some(config.runtime.database_url),
        encryptor_password: config.encryptor_password,
        codegen_backend: config.codegen_backend,
    };
    let app = yudao_server::assemble(ctx, options);
    app.websocket.start(&config.sender_brokers).await?;
    app.sse.start(&config.sender_brokers).await?;
    tracing::info!(
        websocket = config_sender(app.websocket.config().enable, app.websocket.config().sender),
        sse = config_sender(app.sse.config().enable, app.sse.config().sender),
        "推送发送器"
    );
    app.scheduler.start().await?;
    let listener = TcpListener::bind(config.server_addr).await?;
    tracing::info!(addr = %listener.local_addr()?, "开始监听");
    let sse = app.sse.clone();
    serve(
        listener,
        app.router,
        shutdown_signal(),
        // 先结束 SSE 长连接再等进行中的请求（Java `SseHeartbeatScheduler#stop` 先于 Web 服务器停机）
        move || {
            sse.shutdown();
        },
        deadline,
    )
    .await?;
    Ok(())
}

/// 监听并处理请求，`signal` 完成即开始优雅停机：立刻定下截止时间（信号后 `SHUTDOWN_GRACE_PERIOD`）
/// 写入 `deadline`，执行 `on_stop`，再让 Axum 开始排空，最多等到截止时间。收到停机信号前不设期限；
/// 没有收到信号就结束（如监听出错）时 `deadline` 保持 `None`。
async fn serve(
    listener: TcpListener,
    router: axum::Router,
    signal: impl Future<Output = ()> + Send + 'static,
    on_stop: impl FnOnce() + Send + 'static,
    deadline: &mut Option<Instant>,
) -> std::io::Result<()> {
    let (stopping, mut stopped) = tokio::sync::oneshot::channel();
    let serve = axum::serve(
        listener,
        router.into_make_service_with_connect_info::<std::net::SocketAddr>(),
    )
    .with_graceful_shutdown(async move {
        signal.await;
        let stop_at = Instant::now() + SHUTDOWN_GRACE_PERIOD;
        on_stop();
        // 截止时间先于 Axum 排空发出：这个回调返回后 Axum 才开始排空
        let _ = stopping.send(stop_at);
    })
    .into_future();
    tokio::pin!(serve);
    let stop_at = tokio::select! {
        result = &mut serve => {
            // 没有活动连接时排空可能立刻完成、先于下面的分支被选中；收到过信号时截止时间此刻
            // 必已发出（见上），照样带出，运行时的关闭同样受它约束
            *deadline = stopped.try_recv().ok();
            return result;
        }
        Ok(stop_at) = &mut stopped => stop_at,
    };
    *deadline = Some(stop_at);
    match tokio::time::timeout_at(stop_at.into(), serve).await {
        Ok(result) => result?,
        Err(_) => tracing::warn!(
            seconds = SHUTDOWN_GRACE_PERIOD.as_secs(),
            "[shutdown] 优雅停机超过期限仍有连接未结束，强制退出"
        ),
    }
    Ok(())
}

/// 收到停机信号后到进程退出的上限：先等进行中的请求与连接结束（HTTP 排空），再关闭运行时
/// （等 `spawn_blocking` 任务），两段共用这一个期限。取 Spring Boot
/// `spring.lifecycle.timeout-per-shutdown-phase` 的默认 30 秒（Java 基线 Boot 3.5.16 默认开启优雅停机）；
/// Spring 按每个生命周期阶段计时，这里是整个停机一个上限，只是近似对应。正常请求与已送达
/// `SHUTDOWN` 的 SSE 连接远早于此结束；到期仍未结束的（客户端不读、写出受阻的连接，等外部依赖的
/// 请求，仍在运行的阻塞任务）随进程退出结束。没有收到停机信号时不限时。
const SHUTDOWN_GRACE_PERIOD: Duration = Duration::from_secs(30);

/// 启动日志里的发送器名，关闭时为 `disabled`。
fn config_sender(enabled: bool, sender: yudao_framework::websocket::SenderType) -> &'static str {
    if enabled { sender.as_str() } else { "disabled" }
}

/// SIGINT（Ctrl-C）或 SIGTERM 到达时优雅停机：不再接受新连接，等待进行中的请求结束。
async fn shutdown_signal() {
    let ctrl_c = async {
        if let Err(error) = tokio::signal::ctrl_c().await {
            // 注册失败时不主动停服，由其它信号或进程默认行为结束
            tracing::error!(%error, "监听 SIGINT 失败");
            std::future::pending::<()>().await;
        }
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut signal) => {
                signal.recv().await;
            }
            Err(error) => {
                tracing::error!(%error, "监听 SIGTERM 失败");
                std::future::pending::<()>().await;
            }
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => tracing::info!("收到 SIGINT，开始优雅停机"),
        () = terminate => tracing::info!("收到 SIGTERM，开始优雅停机"),
    }
}

#[cfg(test)]
mod tests {
    use std::sync::mpsc;

    use super::*;

    fn runtime() -> tokio::runtime::Runtime {
        tokio::runtime::Builder::new_multi_thread()
            .enable_all()
            .build()
            .unwrap()
    }

    /// 在运行时上起一个阻塞任务，等它真正开始运行后返回；任务在 `release` 收到消息、发送端被丢弃
    /// 或 `hold` 到期时结束，结束时向返回的通道报告。
    fn blocking_task(
        runtime: &tokio::runtime::Runtime,
        hold: Duration,
    ) -> (mpsc::Sender<()>, mpsc::Receiver<()>) {
        let (started_tx, started) = mpsc::channel();
        let (release, release_rx) = mpsc::channel::<()>();
        let (finished_tx, finished) = mpsc::channel();
        runtime.spawn_blocking(move || {
            started_tx.send(()).unwrap();
            let _ = release_rx.recv_timeout(hold);
            let _ = finished_tx.send(());
        });
        started.recv_timeout(Duration::from_secs(5)).unwrap();
        (release, finished)
    }

    /// 期限内结束的阻塞任务：关闭运行时等它跑完，不提前返回。
    #[test]
    fn runtime_shutdown_waits_for_blocking_task_within_deadline() {
        let runtime = runtime();
        let (_release, finished) = blocking_task(&runtime, Duration::from_millis(300));
        let started = Instant::now();
        shutdown_runtime(runtime, Some(started + Duration::from_secs(10)));
        let elapsed = started.elapsed();
        assert!(finished.try_recv().is_ok(), "关闭返回时阻塞任务未结束");
        assert!(
            elapsed >= Duration::from_millis(250) && elapsed < Duration::from_secs(5),
            "{elapsed:?}"
        );
    }

    /// 停机信号到来时没有活动连接：信号回调返回后 Axum 排空立刻完成，`select!` 的两个分支同时
    /// 就绪、随机选一个。无论选中哪个，都要带出截止时间（否则运行时关闭退回不限时）。单线程运行时上
    /// 信号回调在两次轮询之间整段跑完，两个分支每轮都同时就绪，重复 200 轮覆盖两种选择。
    #[tokio::test]
    async fn idle_server_stop_always_carries_deadline() {
        for _ in 0..200 {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let (stopped_tx, stopped_rx) = mpsc::channel();
            let signaled = Instant::now();
            let mut deadline = None;
            serve(
                listener,
                axum::Router::new(),
                std::future::ready(()),
                move || stopped_tx.send(()).unwrap(),
                &mut deadline,
            )
            .await
            .unwrap();
            assert!(stopped_rx.try_recv().is_ok(), "未执行停机回调");
            let deadline = deadline.expect("收到停机信号后应带出截止时间");
            assert!(
                deadline >= signaled + SHUTDOWN_GRACE_PERIOD
                    && deadline < Instant::now() + SHUTDOWN_GRACE_PERIOD,
                "{:?}",
                deadline - signaled
            );
        }
    }

    /// 超过期限的阻塞任务：关闭运行时在期限到达时返回，不等它结束。
    #[test]
    fn runtime_shutdown_stops_waiting_at_deadline() {
        let runtime = runtime();
        let (release, finished) = blocking_task(&runtime, Duration::from_secs(60));
        let started = Instant::now();
        shutdown_runtime(runtime, Some(started + Duration::from_millis(500)));
        let elapsed = started.elapsed();
        assert!(finished.try_recv().is_err(), "阻塞任务不应在期限内结束");
        assert!(
            elapsed >= Duration::from_millis(450) && elapsed < Duration::from_secs(5),
            "{elapsed:?}"
        );
        // 放行仍在运行的阻塞线程，不留到测试进程结束
        release.send(()).unwrap();
        finished.recv_timeout(Duration::from_secs(5)).unwrap();
    }
}
