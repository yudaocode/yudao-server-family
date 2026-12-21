"""对应 Java yudao-common 的 exception：错误码、业务异常与全局错误码。异常文本的安全投影见同包 safe_exception。"""

from app.framework.common.exception.service_exception import (
    BAD_REQUEST,
    FORBIDDEN,
    INTERNAL_SERVER_ERROR,
    METHOD_NOT_ALLOWED,
    NOT_FOUND,
    NOT_IMPLEMENTED,
    REPEATED_REQUESTS,
    TOO_MANY_REQUESTS,
    UNAUTHORIZED,
    ErrorCode,
    ServiceException,
    format_message,
    invalid_param,
    missing_param,
    type_mismatch,
)

__all__ = [
    "BAD_REQUEST",
    "FORBIDDEN",
    "INTERNAL_SERVER_ERROR",
    "METHOD_NOT_ALLOWED",
    "NOT_FOUND",
    "NOT_IMPLEMENTED",
    "REPEATED_REQUESTS",
    "TOO_MANY_REQUESTS",
    "UNAUTHORIZED",
    "ErrorCode",
    "ServiceException",
    "format_message",
    "invalid_param",
    "missing_param",
    "type_mismatch",
]
