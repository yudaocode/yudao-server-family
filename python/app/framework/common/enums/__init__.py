"""对应 Java yudao-common 的 enums：跨模块通用枚举。"""

from app.framework.common.enums.common_status import STATUS_DISABLE, STATUS_ENABLE, STATUS_VALUES
from app.framework.common.enums.date_interval import (
    DATE_INTERVAL_DAY,
    DATE_INTERVAL_HOUR,
    DATE_INTERVAL_MONTH,
    DATE_INTERVAL_QUARTER,
    DATE_INTERVAL_VALUES,
    DATE_INTERVAL_WEEK,
    DATE_INTERVAL_YEAR,
)
from app.framework.common.enums.terminal import (
    TERMINAL_APP,
    TERMINAL_H5,
    TERMINAL_UNKNOWN,
    TERMINAL_VALUES,
    TERMINAL_WECHAT_MINI_PROGRAM,
    TERMINAL_WECHAT_WAP,
)
from app.framework.common.enums.user_type import USER_TYPE_ADMIN, USER_TYPE_MEMBER

__all__ = [
    "DATE_INTERVAL_DAY",
    "DATE_INTERVAL_HOUR",
    "DATE_INTERVAL_MONTH",
    "DATE_INTERVAL_QUARTER",
    "DATE_INTERVAL_VALUES",
    "DATE_INTERVAL_WEEK",
    "DATE_INTERVAL_YEAR",
    "STATUS_DISABLE",
    "STATUS_ENABLE",
    "STATUS_VALUES",
    "TERMINAL_APP",
    "TERMINAL_H5",
    "TERMINAL_UNKNOWN",
    "TERMINAL_VALUES",
    "TERMINAL_WECHAT_MINI_PROGRAM",
    "TERMINAL_WECHAT_WAP",
    "USER_TYPE_ADMIN",
    "USER_TYPE_MEMBER",
]
