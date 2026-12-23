"""短信验证码，对应 Java SmsCodeServiceImpl 与 SmsCodeRedisDAO（规则同 Go 参照 `system/sms/code.go`）。

与 Java 的差异（python/AGENTS.md 第 13 节）：
- 验证码绑定签发时的请求租户（Java SmsCodeDO 为 @TenantIgnore，租户列恒为 0，A 租户收到的验证码可在 B 租户使用）；
  使用时租户不一致报不存在，且不占错误次数；租户为 0 的旧行在任何租户都不通过。
- 同一手机号的签发经数据库命名锁串行（Java 先查最新一条再插入，并发签发时都通过），没拿到锁按发送过快处理；
  锁与查询、插入在同一事务与连接上，没有租期（Go 参照用 10 秒的 Redis 锁，事务慢过租期时会失去互斥）。
- 签发确认提交后立即把发送交给 PostCommitTasks：之后请求被取消，发送照常执行一次（Java 同步执行，没有取消）。
- 认领按「未使用」条件更新，并发使用时只有一个成功、其余报已使用。
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.framework.common.exception import ServiceException
from app.framework.db import Database, LockRow, NamedLockBusyError, after_commit
from app.framework.tasks import PostCommitTasks
from app.framework.tenant import TenantScope
from app.system.enums import (
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY,
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_DAY,
    SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_HOUR,
    SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY,
    SMS_CODE_EXPIRED,
    SMS_CODE_NOT_FOUND,
    SMS_CODE_SEND_TOO_FAST,
    SMS_CODE_USED,
    SMS_SCENE_TEMPLATE_CODES,
)
from app.system.sms import repository
from app.system.sms.schemas import CODE_PARAM
from app.system.sms.service import SmsService

# 验证码上限：system_sms_code.code 在 MySQL 与 PostgreSQL 都是 varchar(6)
MAX_END_CODE = 999999

# Redis 键（RedisKeyConstants）
KEY_VALIDATE_COUNT = "sms_code_validate_count:{}"
KEY_SEND_IP_COUNT = "sms_code_send_ip_count:{}:{}"
KEY_SEND_IP_HOUR_COUNT = "sms_code_send_ip_hour_count:{}:{}"

# 同一手机号签发的数据库命名锁（Database.locked_transaction 的命名空间，键为手机号）：MySQL 锁名为
# `yudao:sms_code_send:SHA-1(库名:手机号)`，与 PHP、Node.js、115d495 相同（与 b90cf6d 的原样短名不同，从 b90cf6d 切换先
# 排空旧版签发，见 python/AGENTS.md 第 13 节的切换矩阵）
SEND_LOCK_NAMESPACE = "sms_code_send"
SEND_LOCK_ROW = LockRow("system_sms_code", ("mobile", "code", "create_ip", "scene", "today_index", "used"))
# PostgreSQL 咨询锁沿用 b90cf6d 的名称（键为它的 SHA-256 前 8 字节），与 b90cf6d 交叉签发时仍互斥；115d495 的键取
# `sms_code_send:手机号`，与本版不同，从 115d495 切换先排空旧版签发
SEND_ADVISORY_LOCK_NAME = "sms_code_send_lock:{}"

# SmsCodeRedisDAO 的两段 Lua 脚本（原样）
RESERVE_SCRIPT = (
    "local count = redis.call('INCR', KEYS[1])\n"
    "if count == 1 then\n"
    "    redis.call('EXPIRE', KEYS[1], ARGV[2])\n"
    "end\n"
    "if count > tonumber(ARGV[1]) then\n"
    "    redis.call('DECR', KEYS[1])\n"
    "    return 0\n"
    "end\n"
    "return 1\n"
)
RELEASE_SCRIPT = (
    "if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n    return redis.call('DECR', KEYS[1])\nend\nreturn 0\n"
)


class SmsCodeConfigError(ValueError):
    """验证码范围不能生成或写入。"""


class SmsCodeTenantError(RuntimeError):
    """忽略租户的上下文没有可绑定的租户（按系统异常拒绝）。"""


@dataclass(frozen=True)
class SmsCodeConfig:
    """yudao.sms-code.*（SmsCodeProperties）。只有验证码范围可经 YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END 配置；验证码
    范围默认 6 位随机数（Java 的 application.yaml 为方便测试固定成 9999）。"""

    expire_times: timedelta = timedelta(minutes=10)
    send_frequency: timedelta = timedelta(minutes=1)
    send_maximum_quantity_per_day: int = 10
    send_maximum_quantity_per_ip_per_day: int = 20
    send_maximum_quantity_per_ip_per_hour: int = 10
    validate_maximum_quantity: int = 5
    begin_code: int = 100000
    end_code: int = 999999

    def validate(self) -> None:
        """0 ≤ begin ≤ end ≤ MAX_END_CODE（Java 不校验，begin 大于 end 时发送报 IllegalArgumentException，超过 6 位时
        写库失败）。"""
        if self.begin_code < 0 or self.end_code < 0:
            raise SmsCodeConfigError("验证码范围不能为负数")
        if self.begin_code > self.end_code:
            raise SmsCodeConfigError("验证码范围的起始值不能大于结束值")
        if self.end_code > MAX_END_CODE:
            raise SmsCodeConfigError(f"验证码范围的结束值不能超过 {MAX_END_CODE}（验证码列宽 6）")


def code_tenant_id(scope: TenantScope) -> int:
    """验证码绑定的租户：须为真实租户（编号大于 0）。"""
    if scope.tenant_id is None or scope.tenant_id <= 0:
        raise SmsCodeTenantError("短信验证码需要真实租户")
    return scope.tenant_id


def generate_code(config: SmsCodeConfig) -> str:
    """`String.format("%0" + endCode 的位数 + "d", randomInt(beginCode, endCode + 1))`。"""
    width = len(str(config.end_code))
    value = config.begin_code + secrets.randbelow(config.end_code - config.begin_code + 1)
    return f"{value:0{width}d}"


class SmsCodeService:
    def __init__(
        self, database: Database, redis: Redis, sms: SmsService, config: SmsCodeConfig, tasks: PostCommitTasks
    ) -> None:
        config.validate()
        self._db = database
        self._redis = redis
        self._sms = sms
        self._config = config
        self._tasks = tasks

    async def _try_reserve(self, key: str, limit: int, ttl: timedelta) -> bool:
        result = await self._redis.eval(RESERVE_SCRIPT, 1, key, str(limit), str(int(ttl.total_seconds())))
        return int(result) == 1

    async def _release(self, key: str) -> None:
        await self._redis.eval(RELEASE_SCRIPT, 1, key)

    async def send_sms_code(self, scope: TenantScope, operator: int | None, mobile: str, scene: int, ip: str) -> None:
        """SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code，短信日志里遮蔽）。不在事务里：
        发送失败时验证码记录与 IP 额度保留（同 Java）。

        签发事务确认提交后立即把整个发送（查模板与渠道、写发送日志、启动后台发送）交给 PostCommitTasks：之后释放命名锁、
        归还连接或发送准备时请求被取消，发送照常执行且只执行一次；提交前被取消时事务回滚、不发送。请求没被取消时等这次
        发送准备结束，模板、渠道、手机号等校验错误照常返回（同 Java）。"""
        template_code = SMS_SCENE_TEMPLATE_CODES.get(scene)
        if template_code is None:
            raise RuntimeError(f"验证码场景({scene}) 查找不到配置")
        tenant_id = code_tenant_id(scope)
        dispatched: list[asyncio.Task[None]] = []

        def dispatch(code: str) -> None:
            dispatched.append(self._tasks.start(self._send_code(operator, mobile, template_code, code)))

        try:
            await self._create_sms_code(operator, tenant_id, mobile, scene, ip, dispatch)
        except BaseException:
            for task in dispatched:
                self._tasks.detach(task)
            raise
        for task in dispatched:
            await self._tasks.wait(task)

    async def _send_code(self, operator: int | None, mobile: str, template_code: str, code: str) -> None:
        await self._sms.send_single_sms(
            operator,
            mobile=mobile,
            user_id=None,
            user_type=None,
            template_code=template_code,
            template_params={CODE_PARAM: code},
            mask_key=CODE_PARAM,
        )

    async def _create_sms_code(
        self, operator: int | None, tenant_id: int, mobile: str, scene: int, ip: str, dispatch: Callable[[str], None]
    ) -> None:
        """SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户），再依次占用 IP 当日
        与当前小时的额度（小时额度不足时归还当日额度）。同一手机号的签发串行：查最新记录、判断与插入在同一个持有数据库
        命名锁（命名空间 `SEND_LOCK_NAMESPACE`、键为手机号）的 READ COMMITTED 事务里（锁与写入同一连接，没有租期，慢事务
        也不会让两次签发都通过），没拿到锁按发送过快处理。事务确认提交后立即以新验证码调用 dispatch。"""
        try:
            async with self._db.locked_transaction(
                SEND_LOCK_NAMESPACE, mobile, row=SEND_LOCK_ROW, advisory_name=SEND_ADVISORY_LOCK_NAME.format(mobile)
            ) as session:
                code = await self._create_locked(session, operator, tenant_id, mobile, scene, ip)
                after_commit(session, lambda: dispatch(code))
        except NamedLockBusyError:
            raise ServiceException.of(SMS_CODE_SEND_TOO_FAST) from None

    async def _create_locked(
        self, session: AsyncSession, operator: int | None, tenant_id: int, mobile: str, scene: int, ip: str
    ) -> str:
        config = self._config
        last = await repository.select_last_code_by_mobile(session, mobile, None)
        last_scene = last
        if last is not None and last["scene"] != scene:
            last_scene = await repository.select_last_code_by_mobile(session, mobile, scene)
        now = self._db.now()
        if last_scene is not None and now - last_scene["create_time"] < config.send_frequency:
            raise ServiceException.of(SMS_CODE_SEND_TOO_FAST)
        last_today = last is not None and _same_day(last["create_time"], now)
        if last is not None and last_today and last["today_index"] >= config.send_maximum_quantity_per_day:
            raise ServiceException.of(SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY)
        day_key = KEY_SEND_IP_COUNT.format(now.strftime("%Y%m%d"), ip)
        if not await self._try_reserve(day_key, config.send_maximum_quantity_per_ip_per_day, timedelta(days=1)):
            raise ServiceException.of(SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_DAY)
        hour_key = KEY_SEND_IP_HOUR_COUNT.format(now.strftime("%Y%m%d%H"), ip)
        if not await self._try_reserve(hour_key, config.send_maximum_quantity_per_ip_per_hour, timedelta(hours=1)):
            await self._release(day_key)
            raise ServiceException.of(SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_HOUR)
        code = generate_code(config)
        values = {
            "mobile": mobile,
            "code": code,
            "scene": scene,
            "today_index": last["today_index"] + 1 if last is not None and last_today else 1,
            "create_ip": ip,
            "used": 0,
            "tenant_id": tenant_id,
        }
        await repository.insert_code(session, values, now, operator)
        return code

    async def use_sms_code(
        self,
        session: AsyncSession,
        scope: TenantScope,
        operator: int | None,
        *,
        mobile: str,
        code: str,
        scene: int,
        used_ip: str,
    ) -> None:
        """SmsCodeServiceImpl#useSmsCode：校验后按「未使用」条件认领，并发认领时只有一个成功、其余报已使用。session 为
        调用方的会话（找回密码时在其事务里）。认领条件同时带手机号、场景与签发租户。"""
        tenant_id = code_tenant_id(scope)
        last = await self._validate_sms_code(session, tenant_id, mobile, code, scene)
        updated = await repository.claim_code(
            session,
            last["id"],
            tenant_id=tenant_id,
            mobile=mobile,
            scene=scene,
            used_ip=used_ip,
            now=self._db.now(),
            op=operator,
        )
        if updated == 0:
            raise ServiceException.of(SMS_CODE_USED)

    async def _validate_sms_code(
        self, session: AsyncSession, tenant_id: int, mobile: str, code: str, scene: int
    ) -> RowMapping:
        """SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条（跨租户取，新签发的使其它租户之前的失效，
        同 Java）；签发租户不一致时报不存在，先于过期、已使用与错误次数；再先过期、已使用，然后预占一次校验次数（达到
        上限报 1_002_014_006），验证码不对时保留这次次数、对时归还。"""
        config = self._config
        last = await repository.select_last_code_by_mobile(session, mobile, scene)
        if last is None or last["tenant_id"] != tenant_id:
            raise ServiceException.of(SMS_CODE_NOT_FOUND)
        if self._db.now() - last["create_time"] >= config.expire_times:
            raise ServiceException.of(SMS_CODE_EXPIRED)
        if last["used"] == 1:
            raise ServiceException.of(SMS_CODE_USED)
        key = KEY_VALIDATE_COUNT.format(last["id"])
        if not await self._try_reserve(key, config.validate_maximum_quantity, config.expire_times):
            raise ServiceException.of(SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY)
        if last["code"] != code:
            raise ServiceException.of(SMS_CODE_NOT_FOUND)
        await self._release(key)
        return last


def _same_day(value: datetime, now: datetime) -> bool:
    """LocalDateTimeUtils.isToday：按服务时区的日期比较。"""
    return value.astimezone(now.tzinfo).date() == now.date()
