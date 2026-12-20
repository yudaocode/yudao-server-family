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

from .detect import DETECT_LIMIT, OCTET_STREAM, detect, detect_by_name, extension, is_image, is_scriptable

__all__ = [
    "DETECT_LIMIT",
    "OCTET_STREAM",
    "detect",
    "detect_by_name",
    "extension",
    "is_image",
    "is_scriptable",
]
