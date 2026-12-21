//! 与其他语言共用 Redis 计划水位和处理器锁，同一处理器的两键始终同槽。

use std::time::Duration;
use yudao_framework::redis::RedisConnection;

use crate::entity::job;

const LEASE_MS: u64 = 30_000;
const GRACE_SECONDS: u64 = 5;

pub(super) struct Lease {
    redis: RedisConnection,
    token: String,
    last: String,
    lock: String,
}

fn keys(name: &str, id: i64) -> (String, String) {
    let prefix = format!("job:{{{name}}}");
    (format!("{prefix}:{id}:last"), format!("{prefix}:lock"))
}

// Redis 的秒边界可能略晚于调度器，等 100 毫秒后仅复核一次原计划。
async fn claim_with_skew<F: Future<Output = redis::RedisResult<String>>>(
    planned: Option<i64>,
    mut eval: impl FnMut(Option<i64>) -> F,
) -> redis::RedisResult<String> {
    let status = eval(planned).await?;
    if status == "outside" && planned.is_some() {
        tokio::time::sleep(Duration::from_millis(100)).await;
        return eval(planned).await;
    }
    Ok(status)
}

impl Lease {
    pub(super) fn new(redis: RedisConnection, model: &job::Model) -> Self {
        let (last, lock) = keys(&model.handler_name, model.id);
        Self {
            redis,
            token: uuid::Uuid::new_v4().simple().to_string(),
            last,
            lock,
        }
    }

    /// 自动触发允许时钟偏差，手动触发由调用方排队等锁。
    pub(super) async fn claim(&self, planned: Option<i64>) -> redis::RedisResult<String> {
        claim_with_skew(planned, |at| self.eval_claim(at)).await
    }

    async fn eval_claim(&self, planned: Option<i64>) -> redis::RedisResult<String> {
        redis::cmd("EVAL")
            .arg(include_str!("claim.lua"))
            .arg(2)
            .arg(&self.last)
            .arg(&self.lock)
            .arg(planned.map_or_else(|| "manual".into(), |v| v.to_string()))
            .arg(&self.token)
            .arg(LEASE_MS)
            .arg(GRACE_SECONDS)
            .query_async(&mut self.redis.clone())
            .await
    }

    async fn owner(&self, action: &str) -> bool {
        let result = redis::cmd("EVAL")
            .arg(include_str!("owner.lua"))
            .arg(1)
            .arg(&self.lock)
            .arg(&self.token)
            .arg(action)
            .query_async::<i64>(&mut self.redis.clone())
            .await;
        matches!(result, Ok(1))
    }

    pub(super) async fn renew(&self) -> bool {
        self.owner(&LEASE_MS.to_string()).await
    }

    /// 与执行任务并行轮询。续租失败时丢弃执行 future，停止处理器和后续重试。
    pub(super) async fn run(&self, work: impl Future<Output = ()>) {
        let heartbeat = async {
            loop {
                tokio::time::sleep(Duration::from_millis(LEASE_MS / 3)).await;
                if !self.renew().await {
                    break;
                }
            }
        };
        tokio::select! {
            () = work => {},
            () = heartbeat => tracing::warn!(key = %self.lock, "集群任务失去租约，取消执行"),
        }
        if !self.owner("release").await {
            tracing::warn!(key = %self.lock, "集群任务释放租约失败");
        }
    }
}

#[cfg(test)]
mod tests {
    #[tokio::test]
    async fn only_automatic_outside_gets_one_recheck() {
        for (at, status, count) in [
            (Some(42), "outside", 2),
            (None, "outside", 1),
            (Some(42), "busy", 1),
            (Some(42), "duplicate", 1),
            (Some(42), "ok", 1),
        ] {
            let mut calls = 0;
            let result = super::claim_with_skew(at, |planned| {
                calls += 1;
                assert_eq!(planned, at);
                std::future::ready(Ok(status.to_owned()))
            })
            .await
            .unwrap();
            assert_eq!(result, status);
            assert_eq!(calls, count);
        }
    }

    #[test]
    fn lease_keys_match_other_runtimes() {
        let (last, lock) = super::keys("demoJob", 42);
        assert_eq!(last, "job:{demoJob}:42:last");
        assert_eq!(lock, "job:{demoJob}:lock");
    }
}
