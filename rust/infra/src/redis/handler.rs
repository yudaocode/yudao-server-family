//! Redis 监控接口与响应 VO，对应 Java `RedisController`。

use std::collections::BTreeMap;

use axum::extract::State;
use serde::Serialize;
use utoipa::ToSchema;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::{Error, Result};

use super::monitor::{command_stats, parse_info};
use crate::InfraCtx;

/// Java `RedisMonitorRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct RedisMonitorRespVo {
    info: BTreeMap<String, String>,
    db_size: JsonLong,
    command_stats: Vec<CommandStat>,
}

#[derive(Debug, Serialize, ToSchema)]
pub(super) struct CommandStat {
    pub(super) command: String,
    pub(super) calls: JsonLong,
    pub(super) usec: JsonLong,
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/redis/get-monitor-info",
    tag = "管理后台 - Redis 监控",
    summary = "获得 Redis 监控信息",
    responses((status = 200, body = CommonResult<RedisMonitorRespVo>))
)]
pub(super) async fn get_redis_monitor_info(
    State(ctx): State<InfraCtx>,
) -> Result<CommonResult<RedisMonitorRespVo>> {
    let mut redis = ctx.redis.clone();
    let info: String = redis::cmd("INFO")
        .query_async(&mut redis)
        .await
        .map_err(Error::internal)?;
    let db_size: i64 = redis::cmd("DBSIZE")
        .query_async(&mut redis)
        .await
        .map_err(Error::internal)?;
    let stats: String = redis::cmd("INFO")
        .arg("commandstats")
        .query_async(&mut redis)
        .await
        .map_err(Error::internal)?;
    Ok(CommonResult::success(Some(RedisMonitorRespVo {
        info: parse_info(&info),
        db_size: JsonLong(db_size),
        command_stats: command_stats(parse_info(&stats))?,
    })))
}
