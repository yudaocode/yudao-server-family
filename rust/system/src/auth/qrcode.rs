//! 扫码登录二维码的 Redis 存取，对应 Java `AdminAuthQrcodeRedisDAO` 与 `AdminAuthQrcodeServiceImpl`。
//!
//! 一个 Hash `auth_qrcode:{二维码编号}:{租户编号}` 保存状态（`status`）、领取凭证摘要（`secretHash`）与确认用户
//! （`userId`），有效期 180 秒；键带租户后缀（Java `TenantContextHolder.getTenantId()` 非空时追加，租户上下文总是
//! 有租户编号）。三段 Lua 脚本与 Java 逐字一致，保证创建、确认、领取各自原子。
//!
//! `AuthQrcodeStatusEnum`（0 等待手机确认，1 手机已确认）按本模块私有常量保存，没有放进 `enums/`。

use std::sync::LazyLock;

use redis::Script;
use sha2::{Digest, Sha256};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::{Error, Result};

use crate::Ctx;
use crate::enums::error_code::{AUTH_QRCODE_ALREADY_CONFIRMED, AUTH_QRCODE_INVALID};

/// Java `AuthQrcodeStatusEnum#WAITING`：等待手机确认。
pub(super) const STATUS_WAITING: i32 = 0;
/// Java `AuthQrcodeStatusEnum#CONFIRMED`：手机已确认，等待电脑领取。
pub(super) const STATUS_CONFIRMED: i32 = 1;

/// Java `AdminAuthQrcodeRedisDAO.EXPIRE_TIME`（秒）。
pub(super) const EXPIRE_SECONDS: i32 = 180;

/// 手机端识别登录二维码的前缀，不包含电脑领取凭证（Java `QRCODE_PREFIX`）。
const QRCODE_PREFIX: &str = "YuDaoLogin:";

/// Java `AuthQrcodeCreateRespVO` 对应的创建结果。
pub(super) struct Created {
    pub qrcode_id: String,
    pub secret: String,
    pub qr_content: String,
}

/// 领取结果：等待确认，或已确认并取走（二维码同时被删除）。
pub(super) enum Polled {
    Waiting,
    Confirmed(i64),
}

/// Java `CREATE_SCRIPT`：已有编号不覆盖。
static CREATE_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end\n\
         redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])\n\
         redis.call('EXPIRE', KEYS[1], ARGV[3])\n\
         return 1\n",
    )
});

/// Java `CONFIRM_SCRIPT`：等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新有效期。
static CONFIRM_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "local status = redis.call('HGET', KEYS[1], 'status')\n\
         if not status then return nil end\n\
         if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end\n\
         if status ~= ARGV[2] then return nil end\n\
         redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])\n\
         return ARGV[1]\n",
    )
});

/// Java `POLL_SCRIPT`：校验领取凭证，返回状态和用户；已确认时原子删除，保证只能领取一次。
static POLL_SCRIPT: LazyLock<Script> = LazyLock::new(|| {
    Script::new(
        "if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end\n\
         local status = redis.call('HGET', KEYS[1], 'status')\n\
         if status == ARGV[2] then return {status} end\n\
         if status ~= ARGV[3] then return {} end\n\
         local userId = redis.call('HGET', KEYS[1], 'userId')\n\
         if not userId then return {} end\n\
         redis.call('DEL', KEYS[1])\n\
         return {status, userId}\n",
    )
});

/// Java `formatKey`：`auth_qrcode:{id}`，有租户时追加 `:{租户编号}`。
fn format_key(tenant: &TenantCtx, qrcode_id: &str) -> String {
    match tenant.id() {
        Some(tenant_id) => format!("auth_qrcode:{qrcode_id}:{tenant_id}"),
        None => format!("auth_qrcode:{qrcode_id}"),
    }
}

/// Java `DigestUtil.sha256Hex`。
fn sha256_hex(value: &str) -> String {
    hex::encode(Sha256::digest(value.as_bytes()))
}

/// Java `IdUtil.simpleUUID()`：32 位小写十六进制。
fn simple_uuid() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}

/// Java `createAuthQrcode`：编号与领取凭证各取一个随机值，Redis 只存凭证的摘要。
pub(super) async fn create(ctx: &Ctx, tenant: &TenantCtx) -> Result<Created> {
    let qrcode_id = simple_uuid();
    let secret = simple_uuid();
    let mut redis = ctx.redis.clone();
    let created: i64 = CREATE_SCRIPT
        .key(format_key(tenant, &qrcode_id))
        .arg(STATUS_WAITING)
        .arg(sha256_hex(&secret))
        .arg(EXPIRE_SECONDS)
        .invoke_async(&mut redis)
        .await?;
    if created != 1 {
        return Err(Error::service(AUTH_QRCODE_INVALID));
    }
    Ok(Created {
        qr_content: format!("{QRCODE_PREFIX}{qrcode_id}"),
        qrcode_id,
        secret,
    })
}

/// Java `confirmAuthQrcode`：二维码不存在、已过期或已被领取报「已失效」；已被其他用户确认报「已被其他用户确认」。
pub(super) async fn confirm(
    ctx: &Ctx,
    tenant: &TenantCtx,
    qrcode_id: &str,
    user_id: i64,
) -> Result<()> {
    let mut redis = ctx.redis.clone();
    let confirmed: Option<String> = CONFIRM_SCRIPT
        .key(format_key(tenant, qrcode_id))
        .arg(user_id.to_string())
        .arg(STATUS_WAITING)
        .arg(STATUS_CONFIRMED)
        .invoke_async(&mut redis)
        .await?;
    let Some(confirmed) = confirmed else {
        return Err(Error::service(AUTH_QRCODE_INVALID));
    };
    if confirmed != user_id.to_string() {
        return Err(Error::service(AUTH_QRCODE_ALREADY_CONFIRMED));
    }
    Ok(())
}

/// Java `pollAuthQrcode`：凭证不对、二维码过期或已被领取都报「已失效」。
pub(super) async fn poll(
    ctx: &Ctx,
    tenant: &TenantCtx,
    qrcode_id: &str,
    secret: &str,
) -> Result<Polled> {
    let mut redis = ctx.redis.clone();
    let result: Vec<String> = POLL_SCRIPT
        .key(format_key(tenant, qrcode_id))
        .arg(sha256_hex(secret))
        .arg(STATUS_WAITING)
        .arg(STATUS_CONFIRMED)
        .invoke_async(&mut redis)
        .await?;
    let Some(status) = result.first() else {
        return Err(Error::service(AUTH_QRCODE_INVALID));
    };
    if *status == STATUS_WAITING.to_string() {
        return Ok(Polled::Waiting);
    }
    // 脚本只在 `userId` 存在时返回第二项；不是整数（被篡改）按系统异常，同 Java `Long.valueOf`
    let user_id = result
        .get(1)
        .and_then(|user_id| user_id.parse::<i64>().ok())
        .ok_or_else(|| Error::internal("扫码登录的用户编号不合法"))?;
    Ok(Polled::Confirmed(user_id))
}

#[cfg(test)]
mod tests {
    use yudao_framework::tenant::TenantCtx;

    use super::{format_key, sha256_hex, simple_uuid};

    #[test]
    fn key_carries_tenant_suffix() {
        assert_eq!(
            format_key(&TenantCtx::Tenant(7), "abc"),
            "auth_qrcode:abc:7"
        );
        assert_eq!(
            format_key(&TenantCtx::Ignore("测试"), "abc"),
            "auth_qrcode:abc"
        );
    }

    /// Hutool `DigestUtil.sha256Hex("abc")`。
    #[test]
    fn sha256_matches_hutool() {
        assert_eq!(
            sha256_hex("abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn simple_uuid_is_32_lowercase_hex() {
        let id = simple_uuid();
        assert_eq!(id.len(), 32);
        assert!(
            id.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        );
    }
}
