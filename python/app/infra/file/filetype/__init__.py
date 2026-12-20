"""按内容和文件名识别文件类型，对应 Java 的 `FileTypeUtils`（底层是 Apache Tika 3.3.1 的 tika-core）。

Tika 的 Java 侧只有 tika-core（没有 tika-parsers，也没有额外的 Detector 服务），`new Tika()` 的 DefaultDetector 退化为
`MimeTypes`：先按 magic 字节和 XML 根元素识别，再把文件名当线索细分。本包用标准库移植了这条路径（移植自 Go 参照
`go/internal/infra/file/filetype`），并内嵌 tika-core 里同一份 `tika-mimetypes.xml`（见同目录 NOTICE）。内部模型的命名与
Tika 一一对应：`MimeTypes`、`MimeType`、`MediaType`、`MediaTypeRegistry`、`Magic`、`MagicMatch`、`AndClause`、
`OrClause`、`MinShouldMatchClause`、`MagicDetector`、`Patterns`、`text_detector`（TextDetector 与 TextStatistics）、
`xml_root`（XmlRootExtractor）、`uri_utils`（java.net.URI）。

公开接口与 Java 的对应：

- `detect(data, name)`：`FileTypeUtils#getMineType(byte[], String)`；`name` 为 None 等价于 `tika.detect(data)`；
- `detect_by_name(name)`：`FileTypeUtils#getMineType(String)`；
- `extension(mime_type)`：`FileTypeUtils#getExtension`，Java 返回 null 的情形（类型串格式非法）返回 None；
- `is_image`、`is_scriptable`：同名方法。

与 Java 的对照结果由 `tests/infra/filetype/testdata` 下的用例表保证，用例由 Go 参照在 JDK 17 + tika-core 3.3.1 +
hutool-core 上实跑生成（本包与 Go 参照共用同一批表，另有 XML 模型转储的 SHA-256 比对）。

已知局限（都只影响畸形输入，用例表里没有差异）：

- XML 根元素由手写的序言解析器提取（`xml_root.py`），近似 JDK 内置 Xerces 的致命错误与分块读取行为：UCS-4 与 EBCDIC
  起始的文档一律视为取不到根元素；GBK、Big5、Shift_JIS、EUC 声明的文档只按「前导字节加尾字节为一个汉字」近似解码；
  XML 1.0 的名字字符表取自 JDK 的 XMLChar，XML 1.1 取第 5 版区间。
- 非法 UTF-8 的惰性解码阈值（前 4 个字符内的非法字节立即失败，其后推进到才失败）由 Go 参照的探针标定，未还原 Xerces 的
  缓冲细节；Go 参照的差分模糊测试对数十万条随机 XML 文档仍有 2 例不一致（根元素之后紧跟非法字节且文档带 DOCTYPE
  内部实体，以及 XML 1.1 加内部实体引用），本包的 XML 序言解析是同一份逻辑的逐行移植，没有重跑模糊测试。
- 序言解析器只记录内部子集里的实体以判断语法，不展开实体、不应用 ATTLIST 默认属性。合法 UTF-8 的普通 SVG 已与固定 Tika
  实测一致；其它 DTD 写法未逐一实跑。
- Java 正则翻译为 Python `re`（`regex_utils.py`）只覆盖这份 XML 与 glob 会用到的构造（`.` 的行终止符、`\\s`、`\\z`、
  `\\b`、x-dbf 的可变长度后行断言）；换成新的 tika-mimetypes.xml 时需要重新核对（模型转储测试会报警）。`(?i)`、`\\d`、
  `\\w` 按 ASCII 处理。
- 大小写转换、空白字符判定、`Zs/Zl/Zp` 类别用 Python 的 Unicode 表（3.12 为 Unicode 15），与 Java 17
  （Unicode 13）不同时，  仅在极少数新增字符上有差异。
- Java 的 `MimeTypes.forName` 会把未知类型登记进全局表，`extension` 不做这件事（不影响任何识别结果）。
- 没有移植 Go 的 `DetectReader`（流式识别）：调用方读取头部 `DETECT_LIMIT` 字节后调用 `detect`。
- `URI.decode` 对 `%XX` 序列按 UTF-8 解码、非法序列换成 U+FFFD，沿用 Python 解码器的「最大可替换子序列」规则；
  Go 参照逐字节替换。两者只在文件名里含非法 `%XX` 字节序列时产生不同数量的替换字符，不影响类型结果。

Python 字符串可以含孤立代理项，等价于 Java 字符串里的孤立 `char`，文件名按 UTF-16 码元处理（扩展名长度、URI 解析）；
传入的 `name` 不需要先做编码转换。
"""

from __future__ import annotations

from .mime_types import MimeTypeError, get_default_mime_types
from .string_utils import contains_ignore_case, ends_with_ignore_case, is_blank

__all__ = [
    "DETECT_LIMIT",
    "OCTET_STREAM",
    "detect",
    "detect_by_name",
    "extension",
    "is_image",
    "is_scriptable",
]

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
