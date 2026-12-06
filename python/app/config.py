"""运行配置：只从 YUDAO_* 环境变量读取，变量名与 Rust、Go 一致。连接串解析失败时不回显原值。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.framework.captcha.engine import CaptchaType
from app.framework.db import DEFAULT_MAX_OPEN_CONNS, DatabaseUrlError, parse_mysql_url
from app.framework.logging import parse_level
from app.framework.redis import RedisUrlError
from app.framework.redis import validate_url as validate_redis_url

_TRUE = ("true", "1", "yes", "on")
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
        parse_mysql_url(database_url)
    except DatabaseUrlError as error:
        raise ConfigError(f"YUDAO_DATABASE_URL {error}") from None
    try:
        validate_redis_url(redis_url)
    except RedisUrlError as error:
        raise ConfigError(f"YUDAO_REDIS_URL {error}") from None
    return Config(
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
    )
