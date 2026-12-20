"""站内信模板的参数名、内容格式化与两个 JSON 列（规则同 Go 参照 `system/notify/params.go`，NotifyProbe 实跑）。"""

from __future__ import annotations

import re

from app.framework.apilog.json_sanitize import quote_json
from app.framework.common.util.json import JsonValue, JsonValueError, NumberText, object_string, parse_first
from app.framework.common.util.text import has_text

# Java 的行终止符：预编译的 Pattern 不带 DOTALL 时 `.` 不匹配它们（\t、\v 等其它控制字符照常匹配）
_LINE_TERMINATORS = "\n\r" + chr(0x85) + chr(0x2028) + chr(0x2029)
# NotifyTemplateServiceImpl.PATTERN_PARAMS `\{(.*?)}`
_PARAMS_PATTERN = re.compile("\\{([^" + _LINE_TERMINATORS + "]*?)}")


class ParamsColumnError(ValueError):
    """system_notify_template.params 不是字符串数组（JacksonTypeHandler 解析失败，按系统异常）。"""


class TemplateParamsColumnError(ValueError):
    """system_notify_message.template_params 不是 JSON 对象（JacksonTypeHandler 解析失败，按系统异常）。"""


def parse_template_content_params(content: str) -> list[str]:
    """NotifyTemplateServiceImpl#parseTemplateContentParams（ReUtil.findAllGroup1）：按出现顺序取出全部参数名，可重复。"""
    return [match.group(1) for match in _PARAMS_PATTERN.finditer(content)]


def format_notify_template_content(content: str, params: dict[str, JsonValue] | None) -> str:
    """NotifyTemplateServiceImpl#formatNotifyTemplateContent（Hutool 5.8.48 `StrUtil.format(template, map)`）：参数为
    null 或空时原样返回；否则按 Map 的顺序逐个把 `{键}` 全部替换成值的 Java toString，值为 null 的键跳过。替换依次
    进行，前面替换进去的文本里的 `{键}` 也会被后面的键替换。"""
    if not params:
        return content
    for key, value in params.items():
        if value is None:
            continue
        content = content.replace("{" + key + "}", object_string(value))
    return content


def encode_params(params: list[str]) -> str:
    """模板参数名列表写库（JacksonTypeHandler，`List<String>` 写成 JSON 数组）。"""
    return "[" + ",".join(quote_json(param) for param in params) + "]"


def decode_params(text: str | None) -> list[str | None] | None:
    """读取模板参数名列表（JacksonTypeHandler，`List<String>`）：NULL 与空白文本（MyBatis-Plus StringUtils.isBlank，
    即 Character.isWhitespace）为 null。成员按 Jackson StringDeserializer：字符串原样，数字取输入里的原文，布尔为
    true/false，null 保留；对象与数组报错。只读第一个根值，其后的文本或第二个根值忽略（JsonUtils 的 ObjectMapper
    没有开启 FAIL_ON_TRAILING_TOKENS）。经接口写入的列总是字符串数组，其它写法只来自历史或导入的数据。"""
    if text is None or not has_text(text):
        return None
    try:
        value = parse_first(text, keep_number_text=True)
    except JsonValueError as error:
        raise ParamsColumnError("模板的 params 不是合法的 JSON") from error
    if value is None:
        return None
    if not isinstance(value, list):
        raise ParamsColumnError("模板的 params 不是字符串数组")
    params: list[str | None] = []
    for item in value:
        if item is None or isinstance(item, NumberText):
            params.append(None if item is None else str.__str__(item))
        elif isinstance(item, bool):
            params.append("true" if item else "false")
        elif isinstance(item, str):
            params.append(item)
        else:
            raise ParamsColumnError("模板的 params 不是字符串数组")
    return params


def decode_template_params(text: str | None) -> dict[str, JsonValue] | None:
    """读取站内信的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null，不是 JSON 对象时
    报错。"""
    if text is None or not has_text(text):
        return None
    try:
        value = parse_first(text)
    except JsonValueError as error:
        raise TemplateParamsColumnError("站内信的 template_params 不是合法的 JSON") from error
    if value is not None and not isinstance(value, dict):
        raise TemplateParamsColumnError("站内信的 template_params 不是 JSON 对象")
    return value
