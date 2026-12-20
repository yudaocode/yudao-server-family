"""扫码登录二维码，对应 Java AdminAuthQrcodeServiceImpl 与 AdminAuthQrcodeRedisDAO（规则同 Go 参照
`system/auth/qrcode.go`）。一个 Redis Hash 保存状态、用户编号和领取凭证摘要，三段 Lua 与 Java 逐字相同。"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.framework.common.exception import ServiceException
from app.framework.tenant import TenantScope
from app.system.error_code import AUTH_QRCODE_ALREADY_CONFIRMED, AUTH_QRCODE_INVALID

# AdminAuthQrcodeServiceImpl.QRCODE_PREFIX：手机端识别登录二维码的前缀，不含领取凭证
QRCODE_PREFIX = "YuDaoLogin:"
# AdminAuthQrcodeRedisDAO.EXPIRE_TIME（秒）
QRCODE_EXPIRE_SECONDS = 180
# AuthQrcodeStatusEnum：等待手机确认、手机已确认等待电脑领取
QRCODE_WAITING = 0
QRCODE_CONFIRMED = 1
# RedisKeyConstants.AUTH_QRCODE
KEY_AUTH_QRCODE = "auth_qrcode:{}"

# 创建等待确认的二维码并原子设置过期时间；已有编号不覆盖。ARGV：等待状态、凭证摘要、有效秒数
CREATE_SCRIPT = (
    "if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end\n"
    "redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])\n"
    "redis.call('EXPIRE', KEYS[1], ARGV[3])\n"
    "return 1\n"
)
# 等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新 TTL。ARGV：用户编号、等待状态、确认状态
CONFIRM_SCRIPT = (
    "local status = redis.call('HGET', KEYS[1], 'status')\n"
    "if not status then return nil end\n"
    "if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end\n"
    "if status ~= ARGV[2] then return nil end\n"
    "redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])\n"
    "return ARGV[1]\n"
)
# 校验领取凭证，返回状态和用户；已确认时原子删除，只能领取一次。ARGV：凭证摘要、等待状态、确认状态
POLL_SCRIPT = (
    "if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end\n"
    "local status = redis.call('HGET', KEYS[1], 'status')\n"
    "if status == ARGV[2] then return {status} end\n"
    "if status ~= ARGV[3] then return {} end\n"
    "local userId = redis.call('HGET', KEYS[1], 'userId')\n"
    "if not userId then return {} end\n"
    "redis.call('DEL', KEYS[1])\n"
    "return {status, userId}\n"
)


class QrcodeResultError(RuntimeError):
    """领取结果缺少用户编号（Java 取 result.get(1) 越界，按系统异常）。"""


def qrcode_key(scope: TenantScope, qrcode_id: str) -> str:
    """auth_qrcode:{qrcodeId}，有租户上下文时追加 :{tenantId}（AdminAuthQrcodeRedisDAO#formatKey）。"""
    key = KEY_AUTH_QRCODE.format(qrcode_id)
    return key if scope.tenant_id is None else f"{key}:{scope.tenant_id}"


def sha256_hex(text: str) -> str:
    """hutool DigestUtil#sha256Hex（UTF-8，小写十六进制）。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def simple_uuid() -> str:
    """hutool IdUtil#simpleUUID：随机 UUID 去掉连字符，32 位小写十六进制。"""
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True)
class CreatedQrcode:
    qrcode_id: str
    secret: str
    qr_content: str
    expires_in: int


class AuthQrcodeService:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def create_auth_qrcode(self, scope: TenantScope) -> CreatedQrcode:
        """AdminAuthQrcodeServiceImpl#createAuthQrcode：编号与领取凭证各是一个 simpleUUID，Redis 只存凭证的 SHA-256
        摘要；二维码内容不含凭证。编号已存在时报 1_002_000_009。"""
        qrcode_id, secret = simple_uuid(), simple_uuid()
        created = await self._redis.eval(
            CREATE_SCRIPT,
            1,
            qrcode_key(scope, qrcode_id),
            str(QRCODE_WAITING),
            sha256_hex(secret),
            str(QRCODE_EXPIRE_SECONDS),
        )
        if int(created) != 1:
            raise ServiceException.of(AUTH_QRCODE_INVALID)
        return CreatedQrcode(qrcode_id, secret, QRCODE_PREFIX + qrcode_id, QRCODE_EXPIRE_SECONDS)

    async def confirm_auth_qrcode(self, scope: TenantScope, qrcode_id: str, user_id: int) -> None:
        """AdminAuthQrcodeServiceImpl#confirmAuthQrcode：过期或已领取报 1_002_000_009，已被别的用户确认报
        1_002_000_010，同一用户重复确认照常成功。"""
        user = str(user_id)
        confirmed = await self._redis.eval(
            CONFIRM_SCRIPT, 1, qrcode_key(scope, qrcode_id), user, str(QRCODE_WAITING), str(QRCODE_CONFIRMED)
        )
        if confirmed is None:
            raise ServiceException.of(AUTH_QRCODE_INVALID)
        if str(confirmed) != user:
            raise ServiceException.of(AUTH_QRCODE_ALREADY_CONFIRMED)

    async def poll_auth_qrcode(self, scope: TenantScope, qrcode_id: str, secret: str) -> tuple[int, int | None]:
        """AdminAuthQrcodeServiceImpl#pollAuthQrcode：返回状态与（确认时的）用户编号；过期、已领取或凭证不正确时报
        1_002_000_009。"""
        result = await self._redis.eval(
            POLL_SCRIPT,
            1,
            qrcode_key(scope, qrcode_id),
            sha256_hex(secret),
            str(QRCODE_WAITING),
            str(QRCODE_CONFIRMED),
        )
        if not result:
            raise ServiceException.of(AUTH_QRCODE_INVALID)
        if str(result[0]) == str(QRCODE_WAITING):
            return QRCODE_WAITING, None
        if len(result) < 2:
            raise QrcodeResultError(f"扫码登录的领取结果缺少用户编号：{result}")
        return QRCODE_CONFIRMED, int(result[1])
