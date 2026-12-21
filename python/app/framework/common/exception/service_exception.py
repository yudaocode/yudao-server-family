"""业务异常与全局错误码，对应 Java ServiceException、GlobalErrorCodeConstants。

service 抛出 ServiceException，由 framework.web 的异常处理转成 HTTP 200 加 code/msg；其它异常按系统异常处理。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ErrorCode:
    """错误码，文案里的 `{}` 按顺序替换（Java ServiceExceptionUtil#doFormat）。"""

    code: int
    msg: str


BAD_REQUEST = ErrorCode(400, "请求参数不正确")
UNAUTHORIZED = ErrorCode(401, "账号未登录")
FORBIDDEN = ErrorCode(403, "没有该操作权限")
NOT_FOUND = ErrorCode(404, "请求未找到")
METHOD_NOT_ALLOWED = ErrorCode(405, "请求方法不正确")
TOO_MANY_REQUESTS = ErrorCode(429, "请求过于频繁，请稍后重试")
INTERNAL_SERVER_ERROR = ErrorCode(500, "系统异常")
NOT_IMPLEMENTED = ErrorCode(501, "功能未实现/未开启")
REPEATED_REQUESTS = ErrorCode(900, "重复请求，请稍后重试")


class ServiceException(Exception):
    """带 Java 错误码与文案的业务异常。"""

    def __init__(self, code: int, msg: str) -> None:
        super().__init__(f"[{code}] {msg}")
        self.code = code
        self.msg = msg

    @classmethod
    def of(cls, error: ErrorCode, *args: object) -> ServiceException:
        return cls(error.code, format_message(error.msg, *args))


def format_message(pattern: str, *args: object) -> str:
    """ServiceExceptionUtil#doFormat：依次替换 `{}`，多余的参数忽略。"""
    if not args:
        return pattern
    parts: list[str] = []
    rest = pattern
    for arg in args:
        index = rest.find("{}")
        if index < 0:
            break
        parts.append(rest[:index])
        parts.append(str(arg))
        rest = rest[index + 2 :]
    parts.append(rest)
    return "".join(parts)


def invalid_param(message: str) -> ServiceException:
    """参数校验失败（MethodArgumentNotValidException / ConstraintViolationException）。"""
    return ServiceException(BAD_REQUEST.code, "请求参数不正确:" + message)


def missing_param(name: str) -> ServiceException:
    """MissingServletRequestParameterException。"""
    return ServiceException(BAD_REQUEST.code, "请求参数缺失:" + name)


def type_mismatch(detail: str | None = None) -> ServiceException:
    """HttpMessageNotReadableException 中的 InvalidFormatException / MismatchedInputException。"""
    if detail is None:
        return ServiceException(BAD_REQUEST.code, "请求参数类型错误")
    return ServiceException(BAD_REQUEST.code, "请求参数类型错误:" + detail)
