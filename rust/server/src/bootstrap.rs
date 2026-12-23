//! 启动装配：读配置、连接数据库与 Redis、组装应用，启动推送发送器与定时任务后开始监听。

use std::time::Instant;

use tokio::net::TcpListener;
use yudao_server::config::Config;

use crate::shutdown::{serve, shutdown_signal};

/// `deadline`：收到停机信号时写入本次停机的截止时间（信号后 `SHUTDOWN_GRACE_PERIOD`）。
pub(crate) async fn run(deadline: &mut Option<Instant>) -> Result<(), Box<dyn std::error::Error>> {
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
        openapi_enable: config.openapi_enable,
        job_cluster_enable: config.job_cluster_enable,
        websocket: config.websocket,
        sse: config.sse,
        database_url: Some(config.runtime.database_url),
        encryptor_password: config.encryptor_password,
        codegen_backend: config.codegen_backend,
    };
    let app = yudao_server::assemble(ctx.clone(), options);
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
    let (stopping, stopped) = tokio::sync::oneshot::channel::<Instant>();
    let served = serve(
        listener,
        app.router,
        shutdown_signal(),
        // 先停止触发定时任务、结束 SSE 长连接，再等进行中的请求（Java `SchedulerFactoryBean` 与
        // `SseHeartbeatScheduler#stop` 都先于 Web 服务器停机）
        move |stop_at| {
            let _ = stopping.send(stop_at);
            sse.shutdown();
        },
        deadline,
    );
    // 与 HTTP 排空同时等执行中的任务，排空用满期限时任务也来得及写完执行日志、释放租约
    let jobs = async {
        if let Ok(stop_at) = stopped.await {
            app.scheduler.stop(stop_at.into()).await;
        }
    };
    let (served, ()) = tokio::join!(served, jobs);
    served?;
    // 客户端已断开的写请求不在 HTTP 排空之内；它们可能发布本地事件，先等它们
    let background = async {
        app.api_log.wait().await;
        ctx.wait_events().await;
    };
    if let Some(stop_at) = *deadline
        && tokio::time::timeout_at(stop_at.into(), background)
            .await
            .is_err()
    {
        tracing::warn!("[shutdown] 停机期限已到，仍有写请求或本地事件未处理完");
    }
    Ok(())
}

/// 启动日志里的发送器名，关闭时为 `disabled`。
fn config_sender(enabled: bool, sender: yudao_framework::websocket::SenderType) -> &'static str {
    if enabled { sender.as_str() } else { "disabled" }
}
