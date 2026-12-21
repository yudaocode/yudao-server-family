"""运行配置：只从 YUDAO_* 环境变量读取，变量名与 Rust、Go 一致。连接串解析失败时不回显原值。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.framework.captcha.engine import CaptchaType
from app.framework.config import parse_level
from app.framework.db import DEFAULT_MAX_OPEN_CONNS, DatabaseUrlError, parse_database_url
from app.framework.db.encryptor import DEFAULT_ENCRYPTOR_PASSWORD, Encryptor
from app.framework.mq.broadcast import SenderConfig
from app.framework.redis import RedisUrlError
from app.framework.redis import validate_url as validate_redis_url
from app.framework.security.push_recheck import DEFAULT_INTERVAL_MS as DEFAULT_PUSH_RECHECK_INTERVAL_MS
from app.framework.security.push_recheck import PushRecheckConfig
from app.framework.sse.handler import SseConfig, parse_duration_millis

_TRUE = ("true", "1", "yes", "on")
SMS_CODE_DEFAULT_BEGIN = 100000
SMS_CODE_DEFAULT_END = 999999
# system_sms_code.code 在 MySQL、PostgreSQL 都是 varchar(6)
SMS_CODE_MAX_END = 999999
_FALSE = ("false", "0", "no", "off")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    database_url: str
    redis_url: str
    host: str
    port: int
    time_zone: ZoneInfo
    captcha_enable: bool
    captcha_type: CaptchaType
    captcha_water_mark: str
    log_level: int
    max_open_conns: int
    # yudao.access-log.enable：默认开启（Java 缺省开启；固定 Java 的 local profile 关闭）；错误日志没有开关
    access_log_enable: bool = True
    openapi_enable: bool = True
    ws_enable: bool = True
    ws_bus: SenderConfig | None = None
    sse_bus: SenderConfig | None = None
    job_cluster_enable: bool = False
    # yudao.sse.*：默认关闭（Java 基线 yudao.sse.enable=false）
    sse: SseConfig = field(default_factory=SseConfig)
    # mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认同 Java）：加密字段的 AES 密钥，启动时检查长度
    encryptor: Encryptor = field(default_factory=lambda: Encryptor(DEFAULT_ENCRYPTOR_PASSWORD))
    # 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE：社交平台的服务端请求改发到这个本机地址；默认空
    social_api_base_override: str = ""
    # yudao.sms-code.begin-code、end-code（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END，同 Go）
    sms_code_begin: int = SMS_CODE_DEFAULT_BEGIN
    sms_code_end: int = SMS_CODE_DEFAULT_END
    # 推送连接的凭据复核间隔（家族做法，Java 没有）：YUDAO_PUSH_RECHECK_INTERVAL、
    # YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL
    push_recheck: PushRecheckConfig = field(default_factory=PushRecheckConfig)

    def __repr__(self) -> str:
        # 连接串可能含密码，不进日志与异常信息
        return (
            f"Config(host={self.host!r}, port={self.port}, time_zone={self.time_zone.key!r}, "
            f"captcha_enable={self.captcha_enable}, captcha_type={self.captcha_type.value!r})"
        )


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = env.get(name, "").strip().lower()
    if value == "":
        return default
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{name} 只能是 true 或 false")


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if not value:
        raise ConfigError(f"缺少环境变量 {name}")
    return value


def _sse_config(env: Mapping[str, str]) -> SseConfig:
    """YUDAO_SSE_*（同 Go），未设置的取 SseProperties 的默认值。时长为毫秒整数或带单位的写法（如 25s、500ms）。"""
    defaults = SseConfig()

    def duration(name: str, default: int) -> int:
        text = env.get(name, "")
        if not text:
            return default
        try:
            return parse_duration_millis(text)
        except ValueError:
            raise ConfigError(f"{name} 不是有效的时长（如 25s、500ms 或毫秒整数）") from None

    failures_text = env.get("YUDAO_SSE_MAX_SEND_FAILURES", "")
    if failures_text and not re.fullmatch(r"[+-]?[0-9]+", failures_text):
        raise ConfigError("YUDAO_SSE_MAX_SEND_FAILURES 只能是整数")
    config = SseConfig(
        enable=_bool(env, "YUDAO_SSE_ENABLE", False),
        heartbeat_interval_ms=duration("YUDAO_SSE_HEARTBEAT_INTERVAL", defaults.heartbeat_interval_ms),
        emitter_timeout_ms=duration("YUDAO_SSE_EMITTER_TIMEOUT", defaults.emitter_timeout_ms),
        retry_interval_ms=duration("YUDAO_SSE_RETRY_INTERVAL", defaults.retry_interval_ms),
        send_timeout_ms=duration("YUDAO_SSE_SEND_TIMEOUT", defaults.send_timeout_ms),
        max_send_failures=int(failures_text) if failures_text else defaults.max_send_failures,
    )
    try:
        config.validate()
    except ValueError as error:
        raise ConfigError(str(error)) from None
    return config


def _push_recheck_config(env: Mapping[str, str]) -> PushRecheckConfig:
    """YUDAO_PUSH_RECHECK_INTERVAL（WebSocket 与 SSE，默认 25s）；YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL 设置时
    WebSocket 优先用它（同 .NET）。时长写法同 SSE，须大于 0（至少 1ms）。"""

    def duration(name: str) -> int | None:
        text = env.get(name, "")
        if not text:
            return None
        try:
            millis = parse_duration_millis(text)
        except ValueError:
            raise ConfigError(f"{name} 不是有效的时长（如 25s、500ms 或毫秒整数）") from None
        if millis < 1:
            raise ConfigError(f"{name} 必须大于 0（至少 1ms）")
        return millis

    shared = duration("YUDAO_PUSH_RECHECK_INTERVAL") or DEFAULT_PUSH_RECHECK_INTERVAL_MS
    websocket = duration("YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL") or shared
    return PushRecheckConfig(websocket_interval_ms=websocket, sse_interval_ms=shared)


def _encryptor(env: Mapping[str, str]) -> Encryptor:
    try:
        return Encryptor(env.get("YUDAO_ENCRYPTOR_PASSWORD") or DEFAULT_ENCRYPTOR_PASSWORD)
    except ValueError as error:
        # 不回显密钥
        raise ConfigError(f"YUDAO_ENCRYPTOR_PASSWORD 不正确：{error}") from None


def _social_api_base_override(env: Mapping[str, str]) -> str:
    """测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE（同 Go）：只接受 http://127.0.0.1:端口（不带路径、查询串与账号），
    社交平台请求里带着社交客户端的密钥与授权码，不能借此转发到其它主机。"""
    text = env.get("YUDAO_SOCIAL_API_BASE_OVERRIDE", "")
    if not text:
        return ""
    invalid = ConfigError("YUDAO_SOCIAL_API_BASE_OVERRIDE 只能是 http://127.0.0.1:端口（仅供测试）")
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        raise invalid from None
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.username is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or port is None
        or not 1 <= port <= 65535
    ):
        raise invalid
    return f"http://127.0.0.1:{port}"


def _sms_code_range(env: Mapping[str, str]) -> tuple[int, int]:
    """YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END（同 Go）：非负整数，默认 100000、999999；要求 0 ≤ 起始 ≤ 结束 ≤ 999999
    （Java 不校验，起始大于结束时发送报 IllegalArgumentException，超过 6 位时写库失败）。"""
    values = []
    names = (("YUDAO_SMS_CODE_BEGIN", SMS_CODE_DEFAULT_BEGIN), ("YUDAO_SMS_CODE_END", SMS_CODE_DEFAULT_END))
    for name, default in names:
        text = env.get(name, "")
        if not text:
            values.append(default)
            continue
        if not (text.isascii() and text.isdigit()):
            raise ConfigError(f"{name} 只能是非负整数")
        values.append(int(text))
    begin, end = values
    if begin > end:
        raise ConfigError("YUDAO_SMS_CODE_BEGIN 不能大于 YUDAO_SMS_CODE_END")
    if end > SMS_CODE_MAX_END:
        raise ConfigError(f"YUDAO_SMS_CODE_END 不能超过 {SMS_CODE_MAX_END}（验证码列宽 6）")
    return begin, end


def load_config(env: Mapping[str, str]) -> Config:
    addr = env.get("YUDAO_SERVER_ADDR") or "127.0.0.1:48080"
    host, sep, port_text = addr.rpartition(":")
    if not sep or not host or not port_text.isdigit() or int(port_text) > 65535:
        raise ConfigError("YUDAO_SERVER_ADDR 格式应为 主机:端口（端口 0 表示随机端口）")
    try:
        time_zone = ZoneInfo(env.get("YUDAO_TIME_ZONE") or "Asia/Shanghai")
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ConfigError("YUDAO_TIME_ZONE 不是有效的时区") from error
    try:
        captcha_type = CaptchaType(env.get("YUDAO_CAPTCHA_TYPE") or CaptchaType.BLOCK_PUZZLE.value)
    except ValueError as error:
        raise ConfigError("YUDAO_CAPTCHA_TYPE 只能是 blockPuzzle、clickWord、pictureWord") from error
    try:
        log_level = parse_level(env.get("YUDAO_LOG_LEVEL") or "info")
    except ValueError as error:
        raise ConfigError("YUDAO_LOG_LEVEL 只能是 debug、info、warn、error") from error
    conns_text = env.get("YUDAO_DATABASE_MAX_OPEN_CONNS") or str(DEFAULT_MAX_OPEN_CONNS)
    if not conns_text.isdigit() or int(conns_text) <= 0:
        raise ConfigError("YUDAO_DATABASE_MAX_OPEN_CONNS 必须是正整数")
    database_url = _required(env, "YUDAO_DATABASE_URL")
    redis_url = _required(env, "YUDAO_REDIS_URL")
    # 连接串在配置阶段校验（退出码 2），错误信息只有固定格式说明，不回显原值
    try:
        parse_database_url(database_url)
    except DatabaseUrlError as error:
        raise ConfigError(f"YUDAO_DATABASE_URL {error}") from None
    try:
        validate_redis_url(redis_url)
    except RedisUrlError as error:
        raise ConfigError(f"YUDAO_REDIS_URL {error}") from None
    sms_code_begin, sms_code_end = _sms_code_range(env)
    try:
        ws_bus = SenderConfig.read(env, "websocket")
        sse_bus = SenderConfig.read(env, "sse")
    except ValueError as error:
        raise ConfigError(str(error)) from None
    ws_enable = _bool(env, "YUDAO_WEBSOCKET_ENABLE", True)
    return Config(
        openapi_enable=_bool(env, "YUDAO_OPENAPI_ENABLE", True),
        ws_enable=ws_enable,
        ws_bus=ws_bus if ws_enable and ws_bus.kind != "local" else None,
        sse_bus=sse_bus if sse_bus.kind != "local" else None,
        database_url=database_url,
        redis_url=redis_url,
        host=host.strip("[]"),
        port=int(port_text),
        time_zone=time_zone,
        captcha_enable=_bool(env, "YUDAO_CAPTCHA_ENABLE", True),
        captcha_type=captcha_type,
        captcha_water_mark=env.get("YUDAO_CAPTCHA_WATER_MARK", "芋道源码"),
        log_level=log_level,
        max_open_conns=int(conns_text),
        access_log_enable=_bool(env, "YUDAO_ACCESS_LOG_ENABLE", True),
        job_cluster_enable=_bool(env, "YUDAO_JOB_CLUSTER_ENABLE", False),
        sse=_sse_config(env),
        encryptor=_encryptor(env),
        social_api_base_override=_social_api_base_override(env),
        sms_code_begin=sms_code_begin,
        sms_code_end=sms_code_end,
        push_recheck=_push_recheck_config(env),
    )
