"""列类型：bit(1) 与 PostgreSQL bool、逻辑删除列、Java Double/Float、numeric(20,0) 主键、`Set<Long>` 的 JSON 列，
以及按配置时区读写的 datetime（时区挂在方言上，由 `Database` 构造时设置）。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, tzinfo
from typing import Any

from sqlalchemy import BigInteger, Boolean, Double, SmallInteger, String, TypeDecorator
from sqlalchemy.dialects.mysql import BIT
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.operators import OperatorClass
from sqlalchemy.types import DateTime, TypeEngine

from app.framework.common.util.collection import dump_long_set, parse_long_set_keep_null
from app.framework.common.util.number import float32_text, round_float32
from app.framework.db.db_type import ORACLE, POSTGRESQL, SQLSERVER

TIME_ZONE_ATTR = "yudao_time_zone"


class Bit(TypeDecorator[bool]):
    """MySQL bit(1)、PostgreSQL bool、Oracle number(1) 与 SQL Server bit：MySQL 驱动读出 b'\\x00' / b'\\x01'，写入用整数
    0/1；PostgreSQL 读写布尔；Oracle、SQL Server 写入整数 0/1。"""

    impl = BIT(1)
    cache_ok = True
    operator_classes = OperatorClass.BOOLEAN

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == POSTGRESQL:
            return dialect.type_descriptor(Boolean())
        return dialect.type_descriptor(SmallInteger() if dialect.name in (ORACLE, SQLSERVER) else BIT(1))

    def process_bind_param(self, value: bool | int | None, dialect: Dialect) -> bool | int | None:
        if value is None:
            return None
        if dialect.name == POSTGRESQL:
            return bool(value)
        return 1 if value else 0

    def process_result_value(self, value: Any, dialect: Dialect) -> bool | None:
        if value is None:
            return None
        if isinstance(value, bytes | bytearray):
            return any(value)
        return bool(value)


class Deleted(Bit):
    """逻辑删除列 `deleted`：MySQL bit(1)，PostgreSQL int2、Oracle number(1)、SQL Server bit（yudao 的建表脚本），条件
    与写入都用 0/1。"""

    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name in (POSTGRESQL, ORACLE, SQLSERVER):
            return dialect.type_descriptor(SmallInteger())
        return dialect.type_descriptor(BIT(1))

    def process_bind_param(self, value: bool | int | None, dialect: Dialect) -> bool | int | None:
        if value is None:
            return None
        return 1 if value else 0


class JavaDouble(TypeDecorator[float]):
    """生成代码的 Double 字段（MySQL double、PostgreSQL double precision）：读写 float。

    MySQL 不能存 Infinity、NaN：Connector/J 9.7.0 的 setDouble 在发送前报 S1009（固定 Java 经真实 HTTP 与 JDBC
    实测，见 python/AGENTS.md 第 13 节），这里同样在执行前报错（系统异常，不写库）；PostgreSQL 照存（pgjdbc 同样
    写入 Infinity）。不经 Decimal：asyncmy 把 Decimal 写成定点数字，MySQL 按最多 65 位的 DECIMAL 字面量截断，
    1.8e308、1e100 会被静默写成 1e65。"""

    impl = Double
    cache_ok = True

    def process_bind_param(self, value: float | None, dialect: Dialect) -> float | None:
        if value is None:
            return None
        value = float(value)
        if dialect.name != POSTGRESQL and not math.isfinite(value):
            raise ValueError(f"'{_java_double_text(value)}' is not a valid numeric or approximate numeric value")
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> float | None:
        return None if value is None else float(value)


class JavaFloat(JavaDouble):
    """生成代码的 Float 字段（MySQL float、PostgreSQL real）：值已是单精度（请求绑定时舍入）。写入时 PostgreSQL 传
    该单精度值本身（pgjdbc 的 setFloat 传 float4），MySQL 传它最短的十进制写法（Connector/J 按文本发送，同
    `Float#toString` 的数字）；不是有限数时同 JavaDouble。读出按单精度取最短写法（Java DO 的 Float 经
    `Float#toString` 输出）。"""

    cache_ok = True

    def process_bind_param(self, value: float | None, dialect: Dialect) -> float | None:
        value = super().process_bind_param(value, dialect)
        if value is None or dialect.name == POSTGRESQL or not math.isfinite(value):
            return value
        return float(float32_text(value))

    def process_result_value(self, value: Any, dialect: Dialect) -> float | None:
        if value is None:
            return None
        number = float(value)
        if not math.isfinite(number):
            return number
        return float(float32_text(round_float32(repr(number))))


def _java_double_text(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    return "Infinity" if value > 0 else "-Infinity"


class NumericId(TypeDecorator[int]):
    """主键在 yudao 的 PostgreSQL 脚本里是 numeric(20,0)（MySQL `bigint unsigned`，如 system_social_user、
    system_social_user_bind）：asyncpg 读出 Decimal，这里统一转回 int，与其它 bigint 主键一致。"""

    impl = BigInteger
    cache_ok = True

    def process_result_value(self, value: Any, dialect: Dialect) -> int | None:
        return None if value is None else int(value)


class LongSet(TypeDecorator[list[int | None]]):
    """`Set<Long>` 的 JSON 文本列（Java `@TableField(typeHandler = JacksonTypeHandler.class)`）：读出整行时就解析，
    内容不合法时整个查询失败，用不用到这一列都一样；成员按 HashSet 顺序，null 成员保留。写入为紧凑 JSON。"""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Iterable[int | None] | None, dialect: Dialect) -> str | None:
        return None if value is None else dump_long_set(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> list[int | None] | None:
        return parse_long_set_keep_null(value)


class LocalDateTime(TypeDecorator[datetime]):
    """MySQL datetime（无时区）按显式配置的时区读写：读出带时区的 datetime，写入前换算到该时区再去掉时区。

    时区挂在 Engine 的方言上（`Database` 构造时设置），与 Java 服务端时区一致。
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("写入 datetime 列的值必须带时区")
        return value.astimezone(_time_zone(dialect)).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=_time_zone(dialect))


def _time_zone(dialect: Dialect) -> tzinfo:
    zone: tzinfo | None = getattr(dialect, TIME_ZONE_ATTR, None)
    if zone is None:
        raise RuntimeError("数据库方言没有配置时区，请通过 Database 创建连接")
    return zone
