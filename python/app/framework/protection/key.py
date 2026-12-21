"""限流、幂等共用的 Key 解析上下文与方法参数拼接。

对应 Java 的 JoinPoint 签名与实参、WebFrameworkUtils 的登录用户、ServletUtils 的客户端 IP，
以及 StrUtils#joinMethodArgs、Hutool SecureUtil#md5。
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import os
import socket
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from functools import cache

from pydantic import BaseModel
from starlette.datastructures import UploadFile
from starlette.requests import HTTPConnection, Request
from starlette.responses import Response

from app.framework.web.request import client_ip
from app.framework.web.security import login_user


@dataclass(frozen=True, slots=True)
class KeyContext:
    """解析 Key 所需的调用信息。

    method 对应 joinPoint.getSignature().toString()：同一个方法必须始终给同一个字符串，建议「模块.类型.方法」。
    args 是参与 Key 的方法实参。未登录、没有请求时 login_user_id、login_user_type、client_ip 为 None，
    拼进 Key 时与 Java 一样是 null。
    """

    method: str
    args: tuple[object, ...] = ()
    login_user_id: int | None = None
    login_user_type: int | None = None
    client_ip: str | None = None

    @classmethod
    def from_request(cls, request: Request | None, method: str, *args: object) -> KeyContext:
        """用当前请求的登录用户与客户端 IP 填好上下文；请求没有经过路由守卫时按未登录处理。"""
        if request is None:
            return cls(method, args)
        try:
            user = login_user(request)
        except RuntimeError:
            user = None
        return cls(
            method,
            args,
            login_user_id=user.id if user is not None else None,
            login_user_type=user.user_type if user is not None else None,
            client_ip=client_ip(request),
        )

    def user_part(self) -> str:
        """用户编号 + 用户类型的拼接（Java Long、Integer 字符串拼接，null 为 "null"）。"""
        return _nullable(self.login_user_id) + _nullable(self.login_user_type)

    def client_ip_part(self) -> str:
        """客户端 IP，没有请求时为 "null"。"""
        return "null" if self.client_ip is None else self.client_ip


def md5(text: str) -> str:
    """Hutool SecureUtil.md5：UTF-8 字节的 MD5，小写十六进制。"""
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


def join_args(args: Sequence[object]) -> str:
    """StrUtils#joinMethodArgs：用 `,` 连接各实参的字符串形式。

    None 为空串；请求、响应、上传文件、读写流这类参数为空串（Java 排除 javax/jakarta.servlet、
    org.springframework.web 包的类型）。其余取值贴近 Java toString，保证同一参数每次得到同一个 Key。
    """
    return ",".join(_arg_string(arg) for arg in args)


def _arg_string(arg: object) -> str:
    if arg is None or isinstance(arg, HTTPConnection | Response | UploadFile | io.IOBase):
        return ""
    return _stringify(arg)


def _stringify(value: object) -> str:
    """Java toString 的近似：布尔 true/false，列表 `[a, b]`，映射 `{k=v}`（排序），
    Lombok @Data 对象 `类型名(字段=值, ...)`，字段名用驼峰别名。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, int | str | Decimal):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, BaseModel):
        fields = type(value).model_fields
        parts = [f"{info.alias or name}={_stringify(getattr(value, name))}" for name, info in fields.items()]
        return f"{type(value).__name__}({', '.join(parts)})"
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        parts = [f"{f.name}={_stringify(getattr(value, f.name))}" for f in dataclasses.fields(value)]
        return f"{type(value).__name__}({', '.join(parts)})"
    if isinstance(value, Mapping):
        # 映射无序：排序后拼接，同一映射每次得到同一个 Key
        items = sorted(f"{_stringify(k)}={_stringify(v)}" for k, v in value.items())
        return "{" + ", ".join(items) + "}"
    if isinstance(value, Set):
        return "[" + ", ".join(sorted(_stringify(item) for item in value)) + "]"
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return "[" + ", ".join(_stringify(item) for item in value) + "]"
    return str(value)


def host_address() -> str:
    """本机主机名解析出的第一个地址（Java InetAddress.getLocalHost().getHostAddress()），解析不了时为 127.0.0.1。"""
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


@cache
def current_node() -> str:
    """节点标识 `主机地址@进程号`（Hutool SystemUtil.getHostInfo().getAddress() + "@" + getCurrentPID()）。"""
    return f"{host_address()}@{os.getpid()}"


def _nullable(value: int | None) -> str:
    return "null" if value is None else str(value)
