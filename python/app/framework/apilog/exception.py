"""错误日志里异常相关的列。Python 没有 Java 的异常类与栈元素，按下面的约定填写（python/AGENTS.md 第 13 节）；文本一律
取 `framework.common.exception.safe_exception` 的安全投影（类型、受控摘要、栈位置），与应用日志同一策略：

- exception_name：异常类的全名（`模块.类名`，内置异常为 `builtins.RuntimeError` 这种形式）；
- exception_message：`类名: 摘要`（hutool ExceptionUtil#getMessage 的格式）；root_cause 取 `__cause__` /
  `__context__` 链的最后一个（ExceptionUtil#getRootCauseMessage）；
- exception_stack_trace：`全名: 摘要` 加 `\\tat 模块.函数限定名(文件:行)` 的调用栈，最内层（抛出处）在前，原因链按
  `Caused by: ` 接在后面，与 Java 栈的顺序相同，按 hutool stacktraceToString 截到 3000 个字符（不加省略号）；
- class/file/method/line：抛出处的帧（Java 取 `getStackTrace()[0]`），class 是模块名加函数限定名里最后一个 `.` 之前的
  部分（方法为类名，嵌套函数为外层函数的 `<locals>`），method 是函数名。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.framework.apilog.params import sub_pre
from app.framework.common.exception.safe_exception import cause_chain, frames, full_name, safe_message, safe_stack_trace

_STACK_TRACE_MAX_LENGTH = 3000


@dataclass(frozen=True, slots=True)
class ExceptionColumns:
    name: str
    message: str
    root_cause_message: str
    stack_trace: str
    class_name: str
    file_name: str
    method_name: str
    line_number: int


def exception_columns(error: BaseException) -> ExceptionColumns:
    top_frames = frames(error.__traceback__)
    class_name = file_name = method_name = ""
    line_number = 0
    if top_frames:
        top = top_frames[0]
        outer, _, method_name = top.qualname.rpartition(".")
        class_name = f"{top.module}.{outer}" if outer else top.module
        file_name, line_number = top.file_name, top.line
    return ExceptionColumns(
        name=full_name(error),
        message=safe_message(error),
        root_cause_message=safe_message(cause_chain(error)[-1]),
        stack_trace=sub_pre(safe_stack_trace(error), _STACK_TRACE_MAX_LENGTH),
        class_name=class_name,
        file_name=file_name,
        method_name=method_name,
        line_number=line_number,
    )
