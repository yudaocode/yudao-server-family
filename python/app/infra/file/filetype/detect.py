"""`FileTypeUtils` 的公开方法：按内容与文件名识别、取扩展名、判断图片与可执行脚本的类型（包说明见 `__init__`）。"""

from __future__ import annotations

from .mime_types import MimeTypeError, get_default_mime_types
from .string_utils import contains_ignore_case, ends_with_ignore_case, is_blank

# 无法识别时的兜底类型，对应 MimeTypes.OCTET_STREAM
OCTET_STREAM = "application/octet-stream"

# 对应 FileTypeUtils.DETECT_LIMIT：通过流探测类型时最多读取的头部字节数
DETECT_LIMIT = 256 * 1024


def detect(data: bytes, name: str | None) -> str:
    """对应 `FileTypeUtils#getMineType(byte[] data, String name)`：先按内容识别，name 非 None 时再把文件名当线索细分。

    name 为 None 等价于 Java 的 `tika.detect(data)`，否则是 `tika.detect(data, name)`；name 不是纯文件名而是路径、URL
    或带 `#` `?` `%` 的字符串时，按 java.net.URI 的规则解析后取最后一段。内部出错（Java 里捕获异常与
    LinkageError 的分支）时
    退回只按文件名识别，见 `detect_by_name`。无法识别返回 `OCTET_STREAM`。
    """
    try:
        return get_default_mime_types().detect(data, name).text
    except Exception:
        return detect_by_name(name or "")


def detect_by_name(name: str) -> str:
    """对应 `FileTypeUtils#getMineType(String name)` 与 `detectByName`：只按文件名（扩展名、整名、glob）识别。

    空白名字（hutool `StrUtil.isBlank`）返回 `OCTET_STREAM`；这里不做 URI 解析，名字原样参与匹配，先精确后小写。
    """
    if is_blank(name):
        return OCTET_STREAM
    try:
        return get_default_mime_types().get_mime_type_by_name(name).name
    except Exception:
        return OCTET_STREAM


def extension(mime_type: str | None) -> str | None:
    """对应 `FileTypeUtils#getExtension`：返回 mime_type 登记的第一个扩展名（含点，如 ".pdf"）。

    类型格式非法（Java 抛 MimeTypeException，记录警告并返回 null）时返回 None；合法但没有登记扩展名（含未登记的类型）
    时返回空串，与 Java 一致。别名按规范类型查找，类型名大小写不敏感，带参数的类型（`text/plain; charset=utf-8`）
    因为不在登记表里返回空串。
    """
    if mime_type is None:
        return None
    try:
        return get_default_mime_types().for_name(mime_type).get_extension()
    except MimeTypeError:
        return None


def is_image(mime_type: str | None) -> bool:
    """对应 `FileTypeUtils#isImage`：以 "image/" 开头（区分大小写）。"""
    return mime_type is not None and mime_type.startswith("image/")


def is_scriptable(mime_type: str | None) -> bool:
    """对应 `FileTypeUtils#isScriptable`：同源直接打开时可能执行脚本的类型，包含 svg 或 html（忽略大小写），
    或以 xml 结尾（忽略大小写）。openxmlformats 的 document、sheet 等不属于此类。"""
    if mime_type is None:
        return False
    return (
        contains_ignore_case(mime_type, "svg")
        or contains_ignore_case(mime_type, "html")
        or ends_with_ignore_case(mime_type, "xml")
    )
