//! 短信验证码，对应 Java `SmsCodeServiceImpl`、`SmsCodeMapper`、`SmsCodeRedisDAO`。
//!
//! `system_sms_code` 忽略租户（`@TenantIgnore`）：发送间隔、每日条数按手机号跨租户计算（同 Java），不因租户
//! 而放宽。验证码另外绑定签发时的租户（Rust 有意偏离 Java，见 `rust/DIFF.md`）：签发写入
//! 请求的租户编号，校验只认该手机号、场景的最新一条且租户须一致，认领的更新条件同样带租户；表的旧行
//! `tenant_id` 为 0（Java 与旧版 Rust 不写此列），不会在任何租户通过。
//!
//! 计数用 Redis Lua 原子预占与归还，脚本与键名同 Java：
//! - `sms_code_validate_count:{id}`：每条验证码的错误次数，有效期同验证码；
//! - `sms_code_send_ip_count:{yyyyMMdd}:{ip}`：IP 当日发送数，有效期 1 天（从首次计数起）；
//! - `sms_code_send_ip_hour_count:{yyyyMMddHH}:{ip}`：IP 当前小时发送数，有效期 1 小时。
//!
//! 「今天」「当前小时」按服务配置的时区（`YUDAO_TIME_ZONE`）计算。没有事务：验证码记录与 IP 额度在发送短信
//! 之前写入，后续发送失败（如模板不存在）也不回退（同 Java）。

use std::collections::BTreeMap;
use std::sync::LazyLock;
use std::time::Duration;

use chrono::NaiveDateTime;
use redis::Script;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::db::not_deleted;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use super::service::send_single_sms;
use crate::entity::sms_code::{self, Column, Entity};
use crate::enums::error_code::{
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY,
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_DAY,
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_HOUR,
    SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY, SMS_CODE_EXPIRED, SMS_CODE_NOT_FOUND,
    SMS_CODE_SEND_TOO_FAST, SMS_CODE_USED,
};
use crate::enums::sms_scene;
use crate::{Ctx, SmsCodeConfig};

const SEND_IP_DAY_TTL_SECONDS: u64 = 24 * 60 * 60;
const SEND_IP_HOUR_TTL_SECONDS: u64 = 60 * 60;

/// Java `SmsCodeRedisDAO.RESERVE_SCRIPT`：`ARGV[1]` 上限，`ARGV[2]` 首次计数时设置的有效期（秒）。
static RESERVE_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "local count = redis.call('INCR', KEYS[1])\n\
         if count == 1 then\n\
             redis.call('EXPIRE', KEYS[1], ARGV[2])\n\
         end\n\
         if count > tonumber(ARGV[1]) then\n\
             redis.call('DECR', KEYS[1])\n\
             return 0\n\
         end\n\
         return 1\n",
    )
});

/// Java `SmsCodeRedisDAO.RELEASE_SCRIPT`：大于 0 时减一，不会重建已过期的键。
static RELEASE_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n\
             return redis.call('DECR', KEYS[1])\n\
         end\n\
         return 0\n",
    )
});

async fn try_reserve(ctx: &Ctx, key: &str, limit: i32, ttl_seconds: u64) -> Result<bool> {
    let mut redis = ctx.redis.clone();
    let result: i64 = RESERVE_SCRIPT
        .key(key)
        .arg(limit)
        .arg(ttl_seconds)
        .invoke_async(&mut redis)
        .await?;
    Ok(result == 1)
}

async fn release(ctx: &Ctx, key: &str) -> Result<()> {
    let mut redis = ctx.redis.clone();
    let _: i64 = RELEASE_SCRIPT.key(key).invoke_async(&mut redis).await?;
    Ok(())
}

fn validate_count_key(id: i64) -> String {
    format!("sms_code_validate_count:{id}")
}

fn send_ip_day_key(ip: &str, now: NaiveDateTime) -> String {
    format!("sms_code_send_ip_count:{}:{ip}", now.format("%Y%m%d"))
}

fn send_ip_hour_key(ip: &str, now: NaiveDateTime) -> String {
    format!(
        "sms_code_send_ip_hour_count:{}:{ip}",
        now.format("%Y%m%d%H")
    )
}

/// 取最新一条验证码的范围：按手机号跨租户。发送间隔、每日条数跨租户计算，且新签发的验证码使其它租户之前的
/// 验证码失效（同 Java `@TenantIgnore`）；租户是否一致由 [`validate_sms_code`] 在取到之后判断。
const LATEST_CODE_SCOPE: TenantCtx =
    TenantCtx::Ignore("短信验证码按手机号跨租户取最新一条，发送间隔、每日条数跨租户计算");

/// Java `SmsCodeMapper#selectLastByMobile(mobile, null, scene)`：最新一条（`ORDER BY id DESC`），`tenant` 给出租户范围。
async fn select_last_by_mobile<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    mobile: &str,
    scene: Option<i32>,
) -> Result<Option<sms_code::Model>> {
    let mut select = Entity::find()
        .filter(tenant.condition(Column::TenantId))
        .filter(Column::Mobile.eq(mobile))
        .filter(not_deleted(Entity));
    if let Some(scene) = scene {
        select = select.filter(Column::Scene.eq(scene));
    }
    Ok(select.order_by_desc(Column::Id).one(db).await?)
}

fn elapsed_millis(since: NaiveDateTime, now: NaiveDateTime) -> i64 {
    (now - since).num_milliseconds()
}

/// Java `String.format("%0{len(endCode)}d", random[begin, end])`。
fn generate_code(config: &SmsCodeConfig) -> String {
    let width = config.end_code.to_string().len();
    let value = if config.begin_code >= config.end_code {
        config.end_code
    } else {
        rand::random_range(config.begin_code..=config.end_code)
    };
    format!("{value:0width$}")
}

/// 验证码绑定的租户：须为真实租户（编号大于 0）。忽略租户的上下文没有可绑定的租户，按系统异常拒绝。
pub(crate) fn code_tenant_id(tenant: &TenantCtx) -> Result<i64> {
    let tenant_id = tenant.required_id("短信验证码")?;
    if tenant_id <= 0 {
        return Err(Error::internal("短信验证码需要真实租户"));
    }
    Ok(tenant_id)
}

/// Java `SmsCodeServiceImpl#sendSmsCode`：创建验证码并按场景的模板发送（`userId`、`userType` 为空）。
/// 短信日志遮蔽 `code` 参数（Java 原样记录，持有日志查询权限即可读到有效验证码）。验证码绑定 `tenant`。
///
/// 签发与发送在独立任务里完成：客户端中途断开时 axum 丢弃处理器的 future，验证码已写入就必须照常发送（Java 的
/// 事务与异步发送也不随连接断开回滚）。同一手机号的签发串行，见 [`SendLock`]。
pub(crate) async fn send_sms_code(
    ctx: &Ctx,
    tenant: &TenantCtx,
    mobile: &str,
    scene: i32,
    create_ip: &str,
) -> Result<()> {
    let ctx = ctx.clone();
    let tenant = *tenant;
    let mobile = mobile.to_string();
    let create_ip = create_ip.to_string();
    tokio::spawn(async move {
        send_sms_code_task(&ctx, &tenant, &mobile, scene, &create_ip).await
    })
    .await
    .map_err(Error::internal)?
}

async fn send_sms_code_task(
    ctx: &Ctx,
    tenant: &TenantCtx,
    mobile: &str,
    scene: i32,
    create_ip: &str,
) -> Result<()> {
    let Some(template_code) = sms_scene::template_code(scene) else {
        return Err(Error::internal(format!("验证码场景({scene}) 查找不到配置")));
    };
    let tenant_id = code_tenant_id(tenant)?;
    let lock = SendLock::acquire(ctx, mobile).await?;
    let created = create_sms_code(ctx, tenant_id, mobile, scene, create_ip).await;
    lock.release().await;
    let code = created?;
    let params = BTreeMap::from([("code".to_string(), serde_json::Value::String(code))]);
    send_single_sms(
        ctx,
        None,
        Some(mobile),
        None,
        None,
        template_code,
        Some(&params),
        Some("code"),
    )
    .await?;
    Ok(())
}

const SEND_LOCK_TTL_MS: u64 = 10_000;
const SEND_LOCK_RENEW_EVERY: Duration = Duration::from_secs(3);

/// 比较令牌后续期；令牌不符（锁已丢失）不续。
static LOCK_RENEW_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "if redis.call('GET', KEYS[1]) == ARGV[1] then\n\
             return redis.call('PEXPIRE', KEYS[1], ARGV[2])\n\
         end\n\
         return 0\n",
    )
});

/// 比较令牌后删除，不会误删后来者的锁。
static LOCK_RELEASE_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "if redis.call('GET', KEYS[1]) == ARGV[1] then\n\
             return redis.call('DEL', KEYS[1])\n\
         end\n\
         return 0\n",
    )
});

/// 同一手机号的签发互斥（Java 先查最新一条再插入，并发时都通过，Rust 有意串行，见 `rust/DIFF.md`）。
///
/// Redis 锁带随机令牌，不等待：拿不到按发送过快拒绝。持锁期间由后台任务每 3 秒续期（有效期 10 秒），
/// 写库再慢（等表锁、间隙锁）也不会让锁中途过期；进程异常退出时靠有效期自行释放。
struct SendLock {
    redis: yudao_framework::redis::RedisConnection,
    key: String,
    token: String,
    renew: tokio::task::JoinHandle<()>,
}

impl SendLock {
    async fn acquire(ctx: &Ctx, mobile: &str) -> Result<Self> {
        let key = format!("sms_code_send_lock:{mobile}");
        let token = format!("{:032x}", rand::random::<u128>());
        let mut redis = ctx.redis.clone();
        let acquired: Option<String> = redis::cmd("SET")
            .arg(&key)
            .arg(&token)
            .arg("NX")
            .arg("PX")
            .arg(SEND_LOCK_TTL_MS)
            .query_async(&mut redis)
            .await?;
        if acquired.is_none() {
            return Err(Error::service(SMS_CODE_SEND_TOO_FAST));
        }
        let renew = {
            let (mut redis, key, token) = (redis.clone(), key.clone(), token.clone());
            tokio::spawn(async move {
                loop {
                    tokio::time::sleep(SEND_LOCK_RENEW_EVERY).await;
                    let renewed: std::result::Result<i64, _> = LOCK_RENEW_SCRIPT
                        .key(&key)
                        .arg(&token)
                        .arg(SEND_LOCK_TTL_MS)
                        .invoke_async(&mut redis)
                        .await;
                    if let Err(error) = renewed {
                        tracing::warn!(%error, "短信验证码签发锁续期失败");
                    }
                }
            })
        };
        Ok(Self {
            redis,
            key,
            token,
            renew,
        })
    }

    /// 停止续期并释放；失败只记日志，锁最迟在有效期后自行过期。
    async fn release(mut self) {
        self.renew.abort();
        let released: std::result::Result<i64, _> = LOCK_RELEASE_SCRIPT
            .key(&self.key)
            .arg(&self.token)
            .invoke_async(&mut self.redis)
            .await;
        if let Err(error) = released {
            tracing::warn!(%error, "短信验证码签发锁释放失败");
        }
    }
}

/// Java `createSmsCode`：发送间隔按「手机号 + 场景」、每日上限按手机号，都跨租户计算；手机号通过后再预占 IP
/// 当日、当前小时额度（小时超限时归还当日额度）。新记录写入 `tenant_id`。
async fn create_sms_code(
    ctx: &Ctx,
    tenant_id: i64,
    mobile: &str,
    scene: i32,
    ip: &str,
) -> Result<String> {
    let config = &ctx.config.sms_code;
    let last = select_last_by_mobile(&ctx.db, &LATEST_CODE_SCOPE, mobile, None).await?;
    let last_scene = match &last {
        Some(last) if i32::from(last.scene) != scene => {
            select_last_by_mobile(&ctx.db, &LATEST_CODE_SCOPE, mobile, Some(scene)).await?
        }
        other => other.clone(),
    };
    let now = yudao_framework::common::util::time::now();
    let frequency = i64::try_from(config.send_frequency.as_millis()).unwrap_or(i64::MAX);
    if last_scene.is_some_and(|code| elapsed_millis(code.create_time, now) < frequency) {
        return Err(Error::service(SMS_CODE_SEND_TOO_FAST));
    }
    let last_today = last
        .as_ref()
        .filter(|code| code.create_time.date() == now.date());
    if last_today
        .is_some_and(|code| i32::from(code.today_index) >= config.send_maximum_quantity_per_day)
    {
        return Err(Error::service(
            SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY,
        ));
    }
    let day_key = send_ip_day_key(ip, now);
    if !try_reserve(
        ctx,
        &day_key,
        config.send_maximum_quantity_per_ip_per_day,
        SEND_IP_DAY_TTL_SECONDS,
    )
    .await?
    {
        return Err(Error::service(
            SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_DAY,
        ));
    }
    if !try_reserve(
        ctx,
        &send_ip_hour_key(ip, now),
        config.send_maximum_quantity_per_ip_per_hour,
        SEND_IP_HOUR_TTL_SECONDS,
    )
    .await?
    {
        // 小时超限时未发送，归还已占用的当日额度
        release(ctx, &day_key).await?;
        return Err(Error::service(
            SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_HOUR,
        ));
    }

    let code = generate_code(config);
    let today_index = last_today.map_or(1, |code| code.today_index.saturating_add(1));
    let model = sms_code::ActiveModel {
        mobile: Set(mobile.to_string()),
        code: Set(code.clone()),
        create_ip: Set(ip.to_string()),
        scene: Set(i16::try_from(scene).map_err(Error::internal)?),
        today_index: Set(today_index),
        used: Set(0),
        used_time: Set(None),
        used_ip: Set(None),
        creator: Set(None),
        updater: Set(None),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant_id),
        ..Default::default()
    };
    yudao_framework::db::insert(&ctx.db, model)
        .await?
        .exec(&ctx.db)
        .await?;
    Ok(code)
}

/// Java `useSmsCode`：校验后按 `used = 0` 条件原子认领，并发使用同一验证码时只有一个成功。
/// 只认 `tenant` 签发的验证码。
pub(crate) async fn use_sms_code(
    ctx: &Ctx,
    tenant: &TenantCtx,
    mobile: &str,
    scene: i32,
    code: &str,
    used_ip: &str,
) -> Result<()> {
    use_sms_code_in(ctx, &ctx.db, tenant, mobile, scene, code, used_ip).await
}

/// 同 [`use_sms_code`]，查询与认领都在调用方的连接（事务）上：事务回滚时验证码仍可再用
/// （Java `resetPassword` 的 `@Transactional`），事务期间也不另占连接池的连接。错误次数在 Redis 计数，
/// 不随事务回滚（同 Java）。
pub(crate) async fn use_sms_code_in<C: ConnectionTrait>(
    ctx: &Ctx,
    db: &C,
    tenant: &TenantCtx,
    mobile: &str,
    scene: i32,
    code: &str,
    used_ip: &str,
) -> Result<()> {
    let tenant_id = code_tenant_id(tenant)?;
    let last = validate_sms_code(ctx, db, tenant_id, mobile, scene, code).await?;
    let now = yudao_framework::common::util::time::now();
    // 认领限定在签发租户内：`code_tenant_id` 已确认 `tenant` 是真实租户
    let updated = Entity::update_many()
        .col_expr(Column::Used, Expr::value(1i16))
        .col_expr(Column::UsedTime, Expr::value(now))
        .col_expr(Column::UsedIp, Expr::value(used_ip))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(tenant.condition(Column::TenantId))
        .filter(Column::Id.eq(last.id))
        .filter(Column::Used.eq(0))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?
        .rows_affected;
    if updated == 0 {
        return Err(Error::service(SMS_CODE_USED));
    }
    Ok(())
}

/// Java `validateSmsCode0`：只认该手机号、场景的最后一条验证码（跨租户取最新，新签发的验证码使之前的失效，
/// 同 Java）；每次校验先预占一次错误次数，正确时归还。
///
/// 最后一条不是 `tenant_id` 签发的（含旧行的 0）时，与不存在同样报 1_002_014_000，且先于过期、已使用的判断与
/// 错误次数预占：其它租户既看不到该验证码的状态，也不会耗尽它的错误次数。
async fn validate_sms_code<C: ConnectionTrait>(
    ctx: &Ctx,
    db: &C,
    tenant_id: i64,
    mobile: &str,
    scene: i32,
    code: &str,
) -> Result<sms_code::Model> {
    let config = &ctx.config.sms_code;
    let Some(last) = select_last_by_mobile(db, &LATEST_CODE_SCOPE, mobile, Some(scene)).await?
    else {
        return Err(Error::service(SMS_CODE_NOT_FOUND));
    };
    if last.tenant_id != tenant_id {
        return Err(Error::service(SMS_CODE_NOT_FOUND));
    }
    let now = yudao_framework::common::util::time::now();
    let expire = i64::try_from(config.expire_times.as_millis()).unwrap_or(i64::MAX);
    if elapsed_millis(last.create_time, now) >= expire {
        return Err(Error::service(SMS_CODE_EXPIRED));
    }
    if last.used != 0 {
        return Err(Error::service(SMS_CODE_USED));
    }
    let key = validate_count_key(last.id);
    if !try_reserve(
        ctx,
        &key,
        config.validate_maximum_quantity,
        config.expire_times.as_secs(),
    )
    .await?
    {
        return Err(Error::service(SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY));
    }
    if last.code != code {
        return Err(Error::service(SMS_CODE_NOT_FOUND));
    }
    release(ctx, &key).await?;
    Ok(last)
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use super::*;

    fn config(begin: u32, end: u32) -> SmsCodeConfig {
        SmsCodeConfig {
            begin_code: begin,
            end_code: end,
            expire_times: Duration::from_secs(600),
            ..SmsCodeConfig::default()
        }
    }

    #[test]
    fn code_width_follows_end_code() {
        assert_eq!(generate_code(&config(9999, 9999)), "9999");
        assert_eq!(generate_code(&config(7, 7)), "7");
        for _ in 0..50 {
            let code = generate_code(&config(0, 9999));
            assert_eq!(code.len(), 4);
            assert!(code.chars().all(|c| c.is_ascii_digit()));
        }
    }

    #[test]
    fn redis_keys_follow_java() {
        let now =
            NaiveDateTime::parse_from_str("2026-12-05 09:30:00", "%Y-%m-%d %H:%M:%S").unwrap();
        assert_eq!(validate_count_key(42), "sms_code_validate_count:42");
        assert_eq!(
            send_ip_day_key("10.0.0.1", now),
            "sms_code_send_ip_count:20261205:10.0.0.1"
        );
        assert_eq!(
            send_ip_hour_key("10.0.0.1", now),
            "sms_code_send_ip_hour_count:2026120509:10.0.0.1"
        );
        assert_eq!(sms_scene::template_code(21), Some("admin-sms-login"));
        assert_eq!(sms_scene::template_code(6), None);
    }

    #[test]
    fn code_tenant_requires_real_tenant() {
        assert_eq!(code_tenant_id(&TenantCtx::Tenant(166)).unwrap(), 166);
        assert!(code_tenant_id(&TenantCtx::Tenant(0)).is_err());
        assert!(code_tenant_id(&TenantCtx::Tenant(-1)).is_err());
        assert!(code_tenant_id(&TenantCtx::Ignore("测试")).is_err());
    }
}
