"""文件存储器的配置（Java FileClientConfig 的各个子类）：`@class` JSON 的读写、请求里 config 的 hutool 转换与校验。

- 写出（Jackson）：先写完整类名 `@class`，再按 Java 字段声明顺序写全部字段，null 照常输出；
- 读取库里的 JSON（FileConfigDO.FileClientConfigTypeHandler#parse）：先按完整类名、再按最后一个 `.` 之后的简单类名
  匹配配置类，都不匹配时按系统异常；
- 请求里的 config（Map）按 FileConfigServiceImpl#parseClientConfig：Jackson 写出后由 hutool JSONUtil.toBean 转成
  storage 对应的配置类（字段按名称匹配，未知键与 `@class` 忽略，类型按 hutool 转换），再按 Java 的约束校验。

转换规则与用例取自 Go 参照（hutool 5.8.48、Jackson 2.21.4、JDK 17 实跑，tests/infra/file 的 Java 探针与
config_number_probe.tsv）。
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.framework.apilog.json_sanitize import double_text, quote_json
from app.framework.common.exception import invalid_param
from app.framework.common.util.convert import NumberFormatError, big_decimal_int, hutool_int, hutool_trim
from app.framework.common.util.text import has_text
from app.framework.web.validation import is_java_url
from app.infra.enums import FILE_STORAGE_DB, FILE_STORAGE_FTP, FILE_STORAGE_LOCAL, FILE_STORAGE_S3, FILE_STORAGE_SFTP

CLASS_PREFIX = "cn.iocoder.yudao.module.infra.framework.file.core.client."

_STRING, _INT, _BOOL = "String", "Integer", "Boolean"


@dataclass(frozen=True, slots=True)
class ConfigClass:
    storage: int
    # 完整类名
    name: str
    # (字段名, Java 类型)，按 Java 声明顺序（Jackson 输出顺序）
    fields: tuple[tuple[str, str], ...]


CONFIG_CLASSES = (
    ConfigClass(FILE_STORAGE_DB, CLASS_PREFIX + "db.DBFileClientConfig", (("domain", _STRING),)),
    ConfigClass(
        FILE_STORAGE_LOCAL, CLASS_PREFIX + "local.LocalFileClientConfig", (("basePath", _STRING), ("domain", _STRING))
    ),
    ConfigClass(
        FILE_STORAGE_FTP,
        CLASS_PREFIX + "ftp.FtpFileClientConfig",
        (
            ("basePath", _STRING),
            ("domain", _STRING),
            ("host", _STRING),
            ("port", _INT),
            ("username", _STRING),
            ("password", _STRING),
            ("mode", _STRING),
        ),
    ),
    ConfigClass(
        FILE_STORAGE_SFTP,
        CLASS_PREFIX + "sftp.SftpFileClientConfig",
        (
            ("basePath", _STRING),
            ("domain", _STRING),
            ("host", _STRING),
            ("port", _INT),
            ("username", _STRING),
            ("password", _STRING),
        ),
    ),
    ConfigClass(
        FILE_STORAGE_S3,
        CLASS_PREFIX + "s3.S3FileClientConfig",
        (
            ("endpoint", _STRING),
            ("domain", _STRING),
            ("bucket", _STRING),
            ("accessKey", _STRING),
            ("accessSecret", _STRING),
            ("enablePathStyleAccess", _BOOL),
            ("enablePublicAccess", _BOOL),
            ("region", _STRING),
        ),
    ),
)


class UnknownStorageError(RuntimeError):
    """storage 不在 FileStorageEnum 里：Java getByStorage 返回 null 后 NPE，按系统异常。"""

    def __init__(self) -> None:
        super().__init__("未知的文件存储器")


class StoredConfigError(ValueError):
    """库里的配置 JSON 无法解析或不认识 `@class`（Java 反序列化失败，按系统异常）。"""


def class_of_storage(storage: int) -> ConfigClass | None:
    return next((item for item in CONFIG_CLASSES if item.storage == storage), None)


@dataclass(frozen=True, slots=True)
class ClientConfig:
    """一个文件存储器的配置。values 的值为 None、str、int（Integer）或 bool。"""

    config_class: ConfigClass
    values: Mapping[str, Any]

    @property
    def storage(self) -> int:
        return self.config_class.storage

    def text(self, name: str) -> str:
        value = self.values.get(name)
        return value if isinstance(value, str) else ""

    def to_wire(self) -> dict[str, Any]:
        """响应里的 config：`@class` 在前，其余字段按声明顺序，null 照常输出。"""
        result: dict[str, Any] = {"@class": self.config_class.name}
        for name, _ in self.config_class.fields:
            result[name] = self.values.get(name)
        return result

    def to_json(self) -> str:
        """存进 infra_file_config.config 的 JSON（Jackson 紧凑输出）。"""
        parts = ['{"@class":', quote_json(self.config_class.name)]
        for name, _ in self.config_class.fields:
            value = self.values.get(name)
            parts.append("," + quote_json(name) + ":")
            if value is None:
                parts.append("null")
            elif isinstance(value, bool):
                parts.append("true" if value else "false")
            elif isinstance(value, int):
                parts.append(str(value))
            else:
                parts.append(quote_json(value))
        parts.append("}")
        return "".join(parts)

    def violation(self) -> str | None:
        """ValidationUtils#validate 对配置类的校验，返回第一条违规的文案（Hibernate 的违规集合没有固定顺序，这里按
        字段声明顺序取第一条，S3 的七牛域名检查排最后），全部通过时为 None。"""
        storage = self.storage
        checks: list[str | None] = []
        if storage == FILE_STORAGE_DB:
            checks = [self._not_empty("domain", "domain 不能为空"), self._url("domain", "domain 必须是 URL 格式")]
        elif storage == FILE_STORAGE_LOCAL:
            checks = [
                self._not_empty("basePath", "基础路径不能为空"),
                self._not_empty("domain", "domain 不能为空"),
                self._url("domain", "domain 必须是 URL 格式"),
            ]
        elif storage in (FILE_STORAGE_FTP, FILE_STORAGE_SFTP):
            checks = [
                self._not_empty("basePath", "基础路径不能为空"),
                self._not_empty("domain", "domain 不能为空"),
                self._url("domain", "domain 必须是 URL 格式"),
                self._not_empty("host", "host 不能为空"),
                self._not_null("port", "port 不能为空"),
                self._not_empty("username", "用户名不能为空"),
                self._not_empty("password", "密码不能为空"),
            ]
            if storage == FILE_STORAGE_FTP:
                checks.append(self._not_empty("mode", "连接模式不能为空"))
        elif storage == FILE_STORAGE_S3:
            checks = [
                self._not_null("endpoint", "endpoint 不能为空"),
                self._url("domain", "domain 必须是 URL 格式"),
                self._not_null("bucket", "bucket 不能为空"),
                self._not_null("accessKey", "accessKey 不能为空"),
                self._not_null("accessSecret", "accessSecret 不能为空"),
                self._not_null("enablePathStyleAccess", "enablePathStyleAccess 不能为空"),
                self._not_null("enablePublicAccess", "是否公开访问不能为空"),
            ]
            # @AssertTrue isDomainValid：七牛的 endpoint 必须配置 domain
            if "qiniucs.com" in self.text("endpoint") and self.text("domain") == "":
                checks.append("domain 不能为空")
        return next((message for message in checks if message is not None), None)

    def _not_empty(self, name: str, message: str) -> str | None:
        return message if self.text(name) == "" else None

    def _not_null(self, name: str, message: str) -> str | None:
        return message if self.values.get(name) is None else None

    def _url(self, name: str, message: str) -> str | None:
        value = self.text(name)
        return message if value != "" and not is_java_url(value) else None


def parse_client_config(storage: int, raw: Mapping[str, Any]) -> ClientConfig:
    """FileConfigServiceImpl#parseClientConfig：按 storage 的配置类转换并校验，违规时报「请求参数不正确:文案」。"""
    config_class = class_of_storage(storage)
    if config_class is None:
        raise UnknownStorageError
    config = convert_config(config_class, raw)
    message = config.violation()
    if message is not None:
        raise invalid_param(message)
    return config


_JSON_DECODER = json.JSONDecoder(parse_float=Decimal)


def parse_stored_config(text: str | None) -> ClientConfig | None:
    """FileClientConfigTypeHandler#parse：按 `@class` 的完整类名取配置类；不认识时兼容老版本包路径，按最后一个 `.`
    之后的类名取；都取不到时抛 StoredConfigError。只读第一个 JSON 值（Jackson 不检查之后的内容）。
    NULL 与空白文本读成 None（MyBatis-Plus 3.5.18.1 AbstractJsonTypeHandler：StringUtils.isBlank 按
    Character#isWhitespace，不换行空格不算空白、照常解析）。"""
    if text is None or not has_text(text):
        return None
    try:
        raw, _ = _JSON_DECODER.raw_decode(text.lstrip(" \t\n\r"))
    except (ValueError, RecursionError) as error:
        raise StoredConfigError("文件配置 JSON 无法解析") from error
    if not isinstance(raw, dict):
        raise StoredConfigError("文件配置 JSON 不是对象")
    type_name = raw.get("@class")
    type_name = type_name if isinstance(type_name, str) else ""
    config_class = next((item for item in CONFIG_CLASSES if item.name == type_name), None)
    if config_class is None:
        dot = type_name.rfind(".")
        simple = type_name[dot + 1 :] if dot >= 0 else ""
        if simple:
            config_class = next((item for item in CONFIG_CLASSES if item.name.endswith("." + simple)), None)
    if config_class is None:
        raise StoredConfigError("文件配置缺少或不认识 FileClientConfig 类型")
    return convert_config(config_class, raw)


def convert_config(config_class: ConfigClass, raw: Mapping[str, Any]) -> ClientConfig:
    values: dict[str, Any] = {}
    for name, java_type in config_class.fields:
        values[name] = convert_field(java_type, raw.get(name))
    return ClientConfig(config_class, values)


def convert_field(java_type: str, value: Any) -> Any:
    """hutool Convert（JSONUtil.toBean 的字段转换），value 是 JSON 原值（数字为 int 或 Decimal）：

    - String：字符串原样；数字按 JSON 原文（浮点按 Java Double#toString 再 BigDecimal#toString）；布尔转文本；
      对象、数组转紧凑 JSON；
    - Integer：数字截断小数、取低 32 位；布尔 1/0；字符串见 hutool_int；对象、数组报错；
    - Boolean：数字非 0 为 true；字符串去空白、转小写后在 hutool BooleanUtil 的真值表里为 true，否则 false。
    """
    if value is None:
        return None
    if java_type == _STRING:
        return convert_string(value)
    if java_type == _INT:
        return convert_int(value)
    return convert_bool(value)


def convert_string(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        # Jackson 先读成 Map 再写回：整数照写（-0 读成 Integer 0）
        return str(value)
    if isinstance(value, Decimal):
        # 小数读成 Double、按 Double#toString 写出，hutool 读成 BigDecimal、按 BigDecimal#toString 转字符串；溢出的
        # Double 由 Jackson 写成字符串 Infinity
        number = float(value)
        if math.isinf(number):
            return "Infinity" if number > 0 else "-Infinity"
        if number == 0:
            return "0.0"
        return big_decimal_string(double_text(number))
    return _compact_json(value)


def _compact_json(value: Any) -> str:
    """对象、数组转紧凑 JSON：键按出现顺序，数字按 JSON 原文（hutool toString 在键顺序与数字格式上的边角没有逐一
    对照，python/AGENTS.md 第 13 节）。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | Decimal):
        return str(value)
    if isinstance(value, str):
        return quote_json(value)
    if isinstance(value, list):
        return "[" + ",".join(_compact_json(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(quote_json(str(key)) + ":" + _compact_json(item) for key, item in value.items()) + "}"
    raise TypeError(f"不支持的 JSON 值 {type(value).__name__}")


def big_decimal_string(text: str) -> str:
    """Java new BigDecimal(text).toString()，text 是 Double#toString 的输出（`123.45` 或 `1.2E-5` 这样的形式）：未标度值
    是去掉小数点的全部数字，标度是小数位数减去指数；标度不小于 0 且调整指数不小于 -6 时用定点写法，否则写成
    `d.dddE±n`。"""
    sign = ""
    if text.startswith("-"):
        sign, text = "-", text[1:]
    mantissa, _, exponent_text = text.partition("E")
    exponent = int(exponent_text) if exponent_text else 0
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0") or "0"
    scale = len(fraction) - exponent
    adjusted = len(digits) - 1 - scale
    if scale >= 0 and adjusted >= -6:
        if scale == 0:
            return sign + digits
        if len(digits) <= scale:
            digits = "0" * (scale - len(digits) + 1) + digits
        return sign + digits[: len(digits) - scale] + "." + digits[len(digits) - scale :]
    result = digits[:1]
    if len(digits) > 1:
        result += "." + digits[1:]
    if adjusted >= 0:
        return sign + result + "E+" + str(adjusted)
    return sign + result + "E" + str(adjusted)


def _low_32(number: int) -> int:
    """Long/BigInteger#intValue：取低 32 位。"""
    return ((number & 0xFFFFFFFF) ^ 0x80000000) - 0x80000000


def convert_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return _low_32(value)
    if isinstance(value, Decimal):
        # 小数读成 Double、按 Double#toString 写出，hutool 读成 BigDecimal 后取 intValue
        number = float(value)
        if math.isinf(number):
            raise NumberFormatError
        return big_decimal_int(double_text(number), 32)
    if isinstance(value, str):
        return hutool_int(value)
    raise NumberFormatError


# hutool BooleanUtil.TRUE_SET
_HUTOOL_TRUE = frozenset({"true", "yes", "y", "t", "ok", "1", "on", "是", "对", "真", "對", "√"})


def convert_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, Decimal):
        number = float(value)
        return not math.isinf(number) and number != 0
    if isinstance(value, str):
        return hutool_trim(value).lower() in _HUTOOL_TRUE
    return False
