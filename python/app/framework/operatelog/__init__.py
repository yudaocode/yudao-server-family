"""对应 Java yudao-spring-boot-starter-biz-operatelog（mzt-biz-log 3.0.6）：操作日志的写入与字段差异。"""

from app.framework.operatelog.diff import Diff
from app.framework.operatelog.writer import (
    OperateLogWriter,
    OperateRecord,
    OperateRequest,
    PostCommitLogWriter,
    dispatch,
)

__all__ = ["Diff", "OperateLogWriter", "OperateRecord", "OperateRequest", "PostCommitLogWriter", "dispatch"]
