"""终端，对应 Java TerminalEnum。"""

from __future__ import annotations

TERMINAL_UNKNOWN = 0  # 无法解析到终端时使用
TERMINAL_WECHAT_MINI_PROGRAM = 10  # 微信小程序
TERMINAL_WECHAT_WAP = 11  # 微信公众号
TERMINAL_H5 = 20  # H5 网页
TERMINAL_APP = 31  # 手机 App
TERMINAL_VALUES = (
    TERMINAL_UNKNOWN,
    TERMINAL_WECHAT_MINI_PROGRAM,
    TERMINAL_WECHAT_WAP,
    TERMINAL_H5,
    TERMINAL_APP,
)
