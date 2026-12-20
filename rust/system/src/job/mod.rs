//! 本模块的定时任务处理器：`tokenCleanJob`（`token`，Java `TokenCleanJob`）与 `demoJob`（`demo`，Java `DemoJob`）。

mod demo;
mod token;

use std::sync::Arc;

use yudao_framework::job::JobHandlers;

use self::demo::DemoJob;
use self::token::TokenCleanJob;

/// 本模块提供的定时任务处理器，由 server 交给 Infra 的调度器。
pub fn job_handlers(ctx: &crate::Ctx) -> JobHandlers {
    vec![
        Arc::new(TokenCleanJob(ctx.db.clone())),
        Arc::new(DemoJob(ctx.db.clone())),
    ]
}
