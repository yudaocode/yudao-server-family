"""API 异常数据的处理状态，对应 Java ApiErrorLogProcessStatusEnum。"""

from __future__ import annotations

API_ERROR_LOG_PROCESS_INIT = 0  # 未处理
API_ERROR_LOG_PROCESS_DONE = 1  # 已处理
API_ERROR_LOG_PROCESS_IGNORE = 2  # 已忽略
