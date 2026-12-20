//! 服务入口：初始化日志与运行时；启动装配见 `bootstrap`，停机见 `shutdown`。

mod bootstrap;
mod shutdown;

use std::process::ExitCode;

use tracing_subscriber::EnvFilter;
use yudao_framework::config::{DEFAULT_LOG_LEVEL, LOG_LEVEL_ENV};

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
    let code = match runtime.block_on(bootstrap::run(&mut deadline)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            tracing::error!(%error, "启动失败");
            ExitCode::FAILURE
        }
    };
    shutdown::shutdown_runtime(runtime, deadline);
    code
}
