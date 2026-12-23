//! 与其他语言共用 Redis 计划水位和处理器锁，同一处理器的两键始终同槽。

use std::time::Duration;

use tokio::sync::watch;
use tokio::time::Instant;
use yudao_framework::redis::RedisConnection;

use crate::entity::job;

const LEASE: Duration = Duration::from_secs(30);
/// 计划时刻与 Redis 时间的容忍窗口：过期超过它不再认领，尚早超过它不再等待。
pub(super) const GRACE: Duration = Duration::from_secs(5);
const RENEW_INTERVAL: Duration = Duration::from_secs(10);
/// 续租请求出错后的重试间隔。
const RENEW_RETRY: Duration = Duration::from_secs(1);
/// 续租一直没有得到确认时，比租约到期提前这么久取消执行，留给处理器退出。
const CANCEL_MARGIN: Duration = Duration::from_secs(5);

/// `claim.lua` 的认领结果。
#[derive(Debug, PartialEq, Eq)]
pub(super) enum Claim {
    Held,
    /// 处理器正由其它执行占用。
    Busy,
    /// 该计划时刻已被认领。
    Duplicate,
    /// Redis 时间尚未到计划时刻，还差这么久。
    Early(Duration),
    /// 已晚于计划时刻 [`GRACE`] 以上。
    Expired,
}

impl Claim {
    fn parse(status: &str) -> redis::RedisResult<Self> {
        if let Some(millis) = status.strip_prefix("early:")
            && let Ok(millis) = millis.parse()
        {
            return Ok(Self::Early(Duration::from_millis(millis)));
        }
        match status {
            "ok" => Ok(Self::Held),
            "busy" => Ok(Self::Busy),
            "duplicate" => Ok(Self::Duplicate),
            "expired" => Ok(Self::Expired),
            _ => Err(redis::RedisError::from((
                redis::ErrorKind::UnexpectedReturnType,
                "认领脚本返回未知结果",
                status.to_owned(),
            ))),
        }
    }
}

pub(super) struct Lease {
    redis: RedisConnection,
    token: String,
    last: String,
    lock: String,
    lost: watch::Sender<bool>,
}

fn keys(name: &str, id: i64) -> (String, String) {
    let prefix = format!("job:{{{name}}}");
    (format!("{prefix}:{id}:last"), format!("{prefix}:lock"))
}

impl Lease {
    pub(super) fn new(redis: RedisConnection, model: &job::Model) -> Self {
        let (last, lock) = keys(&model.handler_name, model.id);
        Self {
            redis,
            token: uuid::Uuid::new_v4().simple().to_string(),
            last,
            lock,
            lost: watch::Sender::new(false),
        }
    }

    /// `planned` 为计划时刻（UTC 秒），手动触发为 `None`，只抢执行锁。
    pub(super) async fn claim(&self, planned: Option<i64>) -> redis::RedisResult<Claim> {
        let status: String = redis::cmd("EVAL")
            .arg(include_str!("claim.lua"))
            .arg(2)
            .arg(&self.last)
            .arg(&self.lock)
            .arg(planned.map_or_else(|| "manual".into(), |v| v.to_string()))
            .arg(&self.token)
            .arg(LEASE.as_millis() as u64)
            .arg(GRACE.as_secs())
            .query_async(&mut self.redis.clone())
            .await?;
        Claim::parse(&status)
    }

    /// 按持有令牌续租或释放，返回执行时是否仍持锁。出错时持锁与否未知。
    async fn owner(&self, action: impl redis::ToRedisArgs) -> redis::RedisResult<bool> {
        redis::cmd("EVAL")
            .arg(include_str!("owner.lua"))
            .arg(1)
            .arg(&self.lock)
            .arg(&self.token)
            .arg(action)
            .query_async::<i64>(&mut self.redis.clone())
            .await
            .map(|changed| changed == 1)
    }

    /// 开始新的尝试之前确认仍持锁，没有得到确认都按失锁处理。
    pub(super) async fn renew(&self) -> bool {
        tokio::select! {
            biased;
            () = self.lost() => false,
            held = self.owner(LEASE.as_millis() as u64) => matches!(held, Ok(true)),
        }
    }

    /// 等到失去租约。
    pub(super) async fn lost(&self) {
        // 发送端由自身持有，不会先关闭
        let _ = self.lost.subscribe().wait_for(|lost| *lost).await;
    }

    /// 定期续租，直到失去租约。`confirmed` 是上次确认持锁的请求的发出时刻，Redis 上的到期时间不早于
    /// 它加 [`LEASE`]。锁已易主时立即返回；请求出错时每 [`RENEW_RETRY`] 再试，在到期前
    /// [`CANCEL_MARGIN`] 仍未得到确认也返回。
    async fn keep(&self, mut confirmed: Instant) {
        let mut wait = RENEW_INTERVAL;
        loop {
            tokio::time::sleep(wait).await;
            let sent = Instant::now();
            let renewal = self.owner(LEASE.as_millis() as u64);
            match tokio::time::timeout_at(confirmed + LEASE - CANCEL_MARGIN, renewal).await {
                Ok(Ok(true)) => {
                    confirmed = sent;
                    wait = RENEW_INTERVAL;
                }
                Ok(Err(error)) => {
                    tracing::warn!(key = %self.lock, %error, "集群任务续租出错，稍后重试");
                    wait = RENEW_RETRY;
                }
                Ok(Ok(false)) | Err(_) => return,
            }
        }
    }

    /// 执行 `work` 期间保持续租，结束后释放。失去租约时经 [`Self::lost`] 通知，由 `work` 停止处理器、
    /// 写完执行日志后返回。`claimed` 是认领请求的发出时刻。
    pub(super) async fn run(&self, claimed: Instant, work: impl Future<Output = ()>) {
        let heartbeat = async {
            self.keep(claimed).await;
            tracing::warn!(key = %self.lock, "集群任务失去租约，取消执行");
            self.lost.send_replace(true);
            std::future::pending::<()>().await;
        };
        tokio::select! {
            () = work => {},
            () = heartbeat => {},
        }
        if !matches!(self.owner("release").await, Ok(true)) {
            tracing::warn!(key = %self.lock, "集群任务释放租约失败");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn claim_statuses_distinguish_early_from_expired() {
        for (status, claim) in [
            ("ok", Claim::Held),
            ("busy", Claim::Busy),
            ("duplicate", Claim::Duplicate),
            ("early:1250", Claim::Early(Duration::from_millis(1250))),
            ("expired", Claim::Expired),
        ] {
            assert_eq!(Claim::parse(status).unwrap(), claim);
        }
        for status in ["outside", "early:", "early:-1"] {
            assert!(Claim::parse(status).is_err(), "{status}");
        }
    }

    #[test]
    fn lease_keys_match_other_runtimes() {
        let (last, lock) = keys("demoJob", 42);
        assert_eq!(last, "job:{demoJob}:42:last");
        assert_eq!(lock, "job:{demoJob}:lock");
    }
}
