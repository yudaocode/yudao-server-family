"""日志的 request_params：Servlet 参数表（hutool `JakartaServletUtil#getParamMap`）与 JSON 请求体，删除敏感键后
按 ApiAccessLogFilter、GlobalExceptionHandler 的格式拼成 JSON；以及服务层按 UTF-16 码元的截断。"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from app.framework.apilog.json_sanitize import quote_json, sanitize_json, utf16_text

# ApiAccessLogFilter#SANITIZE_KEYS：访问日志与错误日志的请求参数里一律删除的键（区分大小写）
DEFAULT_SANITIZE_KEYS = (
    "password",
    "token",
    "accessToken",
    "refreshToken",
    "refresh_token",
    "oldPassword",
    "newPassword",
    "secret",
    "clientSecret",
    "client_secret",
    "apiKey",
    "apiSecret",
    "accessKey",
    "accessSecret",
    "privateKey",
    "privateKeyPassphrase",
)


def sanitize_keys(extra: Collection[str]) -> frozenset[str]:
    return frozenset(DEFAULT_SANITIZE_KEYS).union(extra)


def is_sanitized_param(name: str, keys: Collection[str]) -> bool:
    """参数表里要删除的名字：与敏感键完全相同，或是敏感键加 `[]`。后者与业务读取一致（`Params.all` 按 Spring
    RequestParamMethodArgumentResolver 在 `name` 缺失时回退 `name[]`），Java 只删完全同名的键（有意多删，见
    python/AGENTS.md 第 13 节）。"""
    return name in keys or (name.endswith("[]") and name[:-2] in keys)


def utf16_units(text: str) -> list[int]:
    units: list[int] = []
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:
            code -= 0x10000
            units.append(0xD800 + (code >> 10))
            units.append(0xDC00 + (code & 0x3FF))
        else:
            units.append(code)
    return units


def string_hash(text: str) -> int:
    """Java String#hashCode：按 UTF-16 码元 h = 31*h + c（32 位无符号）。"""
    h = 0
    for unit in utf16_units(text):
        h = (31 * h + unit) & 0xFFFFFFFF
    return h


def hash_map_order(names: Sequence[str]) -> list[str]:
    """Java HashMap 的遍历顺序：容量从 16 起按负载因子 0.75 翻倍，桶号是 hashCode 扰动（h ^ h>>>16）后取低位，
    同桶内按插入顺序（同桶超过 8 个转红黑树的情况不模拟，与 Go 参照相同）。"""
    capacity = 16
    while len(names) > capacity * 3 // 4:
        capacity *= 2
    mask = capacity - 1

    def bucket(name: str) -> int:
        h = string_hash(name)
        return (h ^ (h >> 16)) & mask

    return sorted(names, key=bucket)


class ParamMap:
    """hutool getParamMap 得到的 HashMap<String, String>：多值用逗号连接，遍历顺序按 Java HashMap。pairs 是 Tomcat
    参数表（查询串在前，再接表单体参数），名字按首次出现的顺序放入。"""

    def __init__(self, params: Mapping[str, Sequence[str]]) -> None:
        self._values = {name: ",".join(values) for name, values in params.items()}
        self._names = hash_map_order(list(self._values))

    @property
    def empty(self) -> bool:
        """删除敏感键之前判断（CollUtil.isEmpty）。"""
        return not self._names

    def to_json(self, keys: Collection[str]) -> str:
        """Jackson 输出的 JSON 对象（MapUtil.removeAny 删除敏感键后，顺序不变）。"""
        items = (
            f"{quote_json(name)}:{quote_json(self._values[name])}"
            for name in self._names
            if not is_sanitized_param(name, keys)
        )
        return "{" + ",".join(items) + "}"


def _body_json(body: bytes | None, keys: Collection[str]) -> str:
    sanitized = sanitize_json(body, keys)
    return "null" if sanitized is None else quote_json(sanitized)


def access_request_params(params: ParamMap, body: bytes | None, extra: Collection[str]) -> str:
    """访问日志的 request_params（ApiAccessLogFilter#buildApiAccessLog）：
    `{"query":<参数表 JSON 的字符串或 null>,"body":<脱敏后 JSON 的字符串或 null>}`，body 只有 JSON 请求才有。"""
    keys = sanitize_keys(extra)
    query = "null" if params.empty else quote_json(params.to_json(keys))
    return '{"query":' + query + ',"body":' + _body_json(body, keys) + "}"


def error_request_params(params: ParamMap, body: bytes | None, extra: Collection[str]) -> str:
    """错误日志的 request_params（GlobalExceptionHandler#buildExceptionLog）：query 是 JSON 对象（没有参数时为 {}）。"""
    keys = sanitize_keys(extra)
    return '{"query":' + params.to_json(keys) + ',"body":' + _body_json(body, keys) + "}"


def max_length(text: str, limit: int) -> str:
    """yudao StrUtils#maxLength(str, max)（hutool StrUtil.maxLength(str, max-3)）：按 UTF-16 码元计数，超过 max-3 时
    取前 max-3 个码元再接 `...`。截断处落单的代理项按 MySQL Connector/J 写入时的结果记为 ?。"""
    keep = limit - 3
    units = utf16_units(text)
    if len(units) <= keep:
        return text
    return utf16_text(units[:keep]) + "..."


def sub_pre(text: str, count: int) -> str:
    """hutool StrUtil#subPre：取前 count 个 UTF-16 码元（不加省略号）。"""
    units = utf16_units(text)
    if len(units) <= count:
        return text
    return utf16_text(units[:count])
