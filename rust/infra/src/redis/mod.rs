//! Redis 监控，对应 Java `RedisController` 与 `RedisConvert`。

use std::collections::BTreeMap;

use axum::Router;
use axum::extract::State;
use axum::routing::get;
use serde::Serialize;
use utoipa::ToSchema;
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::security::{Access, permission};
use yudao_framework::{Error, Result};

use crate::InfraCtx;

pub(crate) fn admin_router() -> Router<InfraCtx> {
    Access::AUTHENTICATED.apply(Router::new().route(
        "/infra/redis/get-monitor-info",
        permission(get(get_redis_monitor_info), "infra:redis:get-monitor-info"),
    ))
}

/// Java `RedisMonitorRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
struct RedisMonitorRespVo {
    info: BTreeMap<String, String>,
    db_size: JsonLong,
    command_stats: Vec<CommandStat>,
}

#[derive(Debug, Serialize, ToSchema)]
struct CommandStat {
    command: String,
    calls: JsonLong,
    usec: JsonLong,
}

/// `INFO` 的输出转成键值（对应 Java `Properties`）：跳过空行与 `#` 注释，按第一个 `:` 拆分。
fn parse_info(text: &str) -> BTreeMap<String, String> {
    text.lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
        .filter_map(|line| line.split_once(':'))
        .map(|(key, value)| (key.to_string(), value.to_string()))
        .collect()
}

/// Hutool `StrUtil.subBetween(value, before, after)`。
fn sub_between<'a>(value: &'a str, before: &str, after: &str) -> Option<&'a str> {
    let start = value.find(before)? + before.len();
    let rest = &value[start..];
    rest.find(after).map(|end| &rest[..end])
}

fn command_stats(stats: BTreeMap<String, String>) -> Result<Vec<CommandStat>> {
    stats
        .into_iter()
        .map(|(key, value)| {
            let number = |name: &str| -> Result<i64> {
                sub_between(&value, name, ",")
                    .and_then(|text| text.parse().ok())
                    .ok_or_else(|| Error::internal(format!("无法解析 commandstats：{key}:{value}")))
            };
            Ok(CommandStat {
                command: key
                    .split_once("cmdstat_")
                    .map_or(String::new(), |(_, command)| command.to_string()),
                calls: JsonLong(number("calls=")?),
                usec: JsonLong(number("usec=")?),
            })
        })
        .collect()
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/redis/get-monitor-info",
    tag = "管理后台 - Redis 监控",
    summary = "获得 Redis 监控信息"
)]
async fn get_redis_monitor_info(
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_command_stats() {
        let text = "# Commandstats\r\ncmdstat_get:calls=3,usec=12,usec_per_call=4.00,rejected_calls=0\r\ncmdstat_client|setname:calls=1,usec=2,usec_per_call=2.00\r\n";
        let stats = command_stats(parse_info(text)).unwrap();
        assert_eq!(stats.len(), 2);
        assert_eq!(stats[0].command, "client|setname");
        assert_eq!(stats[1].command, "get");
        assert_eq!(stats[1].calls.0, 3);
        assert_eq!(stats[1].usec.0, 12);
    }
}
