use std::process::ExitCode;

use tokio::net::TcpListener;
use tracing_subscriber::EnvFilter;
use yudao_server::config::Config;

#[tokio::main]
async fn main() -> ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        // 输出到文件或管道时不带颜色控制符，便于脚本解析（如 E2E 从日志读取实际监听端口）
        .with_ansi(std::io::IsTerminal::is_terminal(&std::io::stdout()))
        .init();
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            tracing::error!(%error, "启动失败");
            ExitCode::FAILURE
        }
    }
}

async fn run() -> Result<(), Box<dyn std::error::Error>> {
    let config = Config::from_env()?;
    if let Some(name) = &config.time_zone {
        let zone = name
            .parse()
            .map_err(|_| format!("时区 {name:?} 不是合法的 IANA 时区名"))?;
        yudao_framework::time::init_time_zone(zone);
    }
    tracing::info!(time_zone = %yudao_framework::time::time_zone(), "时区");
    let db = yudao_framework::db::connect(&config.database_url).await?;
    yudao_server::check_schema(&db).await?;
    tracing::info!("数据库表结构检查通过");
    let redis = yudao_framework::redis::connect(&config.redis_url).await?;
    tracing::info!("Redis 已连接");

    let ctx = yudao_module_system::Ctx::new(db, redis, config.system)?;
    let options = yudao_server::AppOptions {
        access_log_enable: config.access_log_enable,
        websocket: config.websocket,
        sse: config.sse,
        database_url: Some(config.database_url),
        encryptor_password: config.encryptor_password,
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
    let (stopping, stopped) = tokio::sync::oneshot::channel();
    let serve = axum::serve(
        listener,
        app.router
            .into_make_service_with_connect_info::<std::net::SocketAddr>(),
    )
    .with_graceful_shutdown(async move {
        shutdown_signal().await;
        // 先结束 SSE 长连接再等进行中的请求（Java `SseHeartbeatScheduler#stop` 先于 Web 服务器停机）
        sse.shutdown();
        let _ = stopping.send(());
    })
    .into_future();
    tokio::pin!(serve);
    // 收到停机信号前不设期限；之后最多再等 `SHUTDOWN_GRACE_PERIOD`
    tokio::select! {
        result = &mut serve => return Ok(result?),
        Ok(()) = stopped => {}
    }
    match tokio::time::timeout(SHUTDOWN_GRACE_PERIOD, serve).await {
        Ok(result) => result?,
        Err(_) => tracing::warn!(
            seconds = SHUTDOWN_GRACE_PERIOD.as_secs(),
            "[shutdown] 优雅停机超过期限仍有连接未结束，强制退出"
        ),
    }
    Ok(())
}

/// 收到停机信号后等待进行中的请求与连接结束的上限，对应 Spring Boot
/// `spring.lifecycle.timeout-per-shutdown-phase` 的默认 30 秒（Java 基线 Boot 3.5 默认开启优雅停机）。
/// 正常请求与已送达 `SHUTDOWN` 的 SSE 连接远早于此结束；到期仍未结束的（客户端不读、写出受阻的
/// 连接，或等外部依赖的请求）随进程退出被断开。没有收到停机信号时不限时。
const SHUTDOWN_GRACE_PERIOD: std::time::Duration = std::time::Duration::from_secs(30);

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
