"""标准库 logging 输出 JSON 行：`time`、`level`、`logger`、`msg`，以及 `extra` 传入的字段。

日志只记路径，不带查询串与请求体；凭据不进日志。启动时的「开始监听」一行固定按 INFO 输出，不受日志级别影响，
运行入口据此读出随机端口。
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.framework.common.exception.safe_exception import safe_stack_trace

# color_message 是 uvicorn 附带的终端着色版本，JSON 日志里不要
_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()) | {
    "message",
    "asctime",
    "color_message",
}
LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "warn": logging.WARNING, "error": logging.ERROR}
STARTUP_LOGGER = "yudao.startup"
# 应用日志里异常栈文本的上限（字符）
_ERROR_MAX_LENGTH = 8000


def _truncate(text: str, count: int) -> str:
    return text if len(text) <= count else text[:count]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": "WARN" if record.levelno == logging.WARNING else record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info and record.exc_info[1] is not None:
            # 与 API 错误日志同一安全投影：类型、受控摘要与栈位置，不带原始异常文本与源码行
            payload["error"] = _truncate(safe_stack_trace(record.exc_info[1]), _ERROR_MAX_LENGTH)
        return json.dumps(payload, ensure_ascii=False, default=str)


def parse_level(value: str) -> int:
    level = LEVELS.get(value.strip().lower())
    if level is None:
        raise ValueError("日志级别只能是 debug、info、warn、error")
    return level


def setup_logging(level: int) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger(STARTUP_LOGGER).setLevel(logging.INFO)
