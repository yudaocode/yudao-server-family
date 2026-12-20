"""扫码登录状态，对应 Java AuthQrcodeStatusEnum。"""

from __future__ import annotations

QRCODE_WAITING = 0  # 等待手机确认
QRCODE_CONFIRMED = 1  # 手机已确认，等待电脑领取
