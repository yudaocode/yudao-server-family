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
    let db = yudao_framework::db::connect(&config.database_url).await?;
    yudao_server::check_schema(&db).await?;
    tracing::info!("数据库表结构检查通过");

    let listener = TcpListener::bind(config.server_addr).await?;
    tracing::info!(addr = %listener.local_addr()?, "开始监听");
    axum::serve(listener, yudao_server::app(db))
        .with_graceful_shutdown(shutdown_signal())
        .await?;
    Ok(())
}

async fn shutdown_signal() {
    if let Err(error) = tokio::signal::ctrl_c().await {
        // 注册失败时不主动停服，只能由进程信号默认行为结束
        tracing::error!(%error, "监听退出信号失败");
        std::future::pending::<()>().await;
    }
}
