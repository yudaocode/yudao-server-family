"""社交平台数据的 JSON 读写（数字保留原文，同 Go json.Number）与保存、返回前的凭据清理。"""

from __future__ import annotations

import json
from typing import Any

# 原始数据列（raw_token_info、raw_user_info）保存的最大字符数
RAW_INFO_MAX_CHARS = 1024
TRUNCATED_JSON = '{"truncated":true}'


class JsonNumber(str):
    """JSON 数字的原文（同 Go json.Number），写回时照原文输出。"""

    __slots__ = ()


def _reject_constant(name: str) -> Any:
    raise ValueError(f"不支持的 JSON 常量 {name}")


_DECODER = json.JSONDecoder(parse_int=JsonNumber, parse_float=JsonNumber, parse_constant=_reject_constant)
_JSON_SPACES = " \t\n\r"


def loads(text: str) -> Any:
    """解析一个 JSON 值，数字保留原文；前后只允许空白（Go Decoder 后接 Token 为 EOF）。失败抛 ValueError。"""
    start = len(text) - len(text.lstrip(_JSON_SPACES))
    value, end = _DECODER.raw_decode(text, start)
    if text[end:].strip(_JSON_SPACES):
        raise ValueError("JSON 值之后有多余内容")
    return value


def dumps(value: Any) -> str:
    """紧凑 JSON，不转义 <、>、&（同 Jackson）；对象的键按字典序（同 Go 的 map），数字原文照写。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, JsonNumber):
        return str.__str__(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(dumps(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(value.items())
        return "{" + ",".join(json.dumps(key, ensure_ascii=False) + ":" + dumps(item) for key, item in items) + "}"
    raise TypeError(f"不支持的 JSON 值 {type(value).__name__}")


# 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线）
_CREDENTIAL_KEYS = frozenset(
    (
        "accesstoken",
        "refreshtoken",
        "idtoken",
        "accesscode",
        "code",
        "oauthtoken",
        "oauthtokensecret",
        "sessionkey",
        "mackey",
        "userticket",
        "token",
        "secret",
    )
)


def _is_credential_key(key: str) -> bool:
    return key.replace("_", "").lower() in _CREDENTIAL_KEYS


def _scrub(value: Any) -> None:
    """递归删除凭据字段，原地修改。"""
    if isinstance(value, dict):
        for key in [key for key in value if _is_credential_key(key)]:
            del value[key]
        for item in value.values():
            _scrub(item)
    elif isinstance(value, list):
        for item in value:
            _scrub(item)


def fit_column(text: str) -> str:
    """超过列宽（RAW_INFO_MAX_CHARS 个字符）时返回 {"truncated":true}，不存截断后不合法的半个 JSON。"""
    return TRUNCATED_JSON if len(text) > RAW_INFO_MAX_CHARS else text


def raw_user_info_json(value: Any) -> str:
    """保存用的用户数据 JSON（raw_user_info）：递归删除凭据字段，键按字典序，None 为 null，超过列宽存
    {"truncated":true}。不修改入参。"""
    copied = loads(dumps(value))
    _scrub(copied)
    return fit_column(dumps(copied))


def scrub_json(text: str) -> str | None:
    """返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则为 None（库里可能有 Java 写入的完整令牌）。"""
    try:
        value = loads(text)
    except ValueError:
        return None
    _scrub(value)
    return dumps(value)
