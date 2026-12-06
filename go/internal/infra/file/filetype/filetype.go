// Package filetype 按内容和文件名识别文件类型，对应 Java 的 FileTypeUtils（底层是 Apache Tika 3.3.1 的 tika-core）。
//
// Tika 的 Java 侧只有 tika-core（没有 tika-parsers，也没有额外的 Detector 服务），`new Tika()` 的 DefaultDetector
// 退化为 MimeTypes：先按 magic 字节和 XML 根元素识别，再把文件名当线索细分。本包用标准库移植了这条路径，
// 并内嵌 tika-core 里同一份 tika-mimetypes.xml（见同目录 NOTICE）。内部模型的命名与 Tika 一一对应：
// mimeTypes、mimeType、mediaType、mediaTypeRegistry、magic、magicMatch、andClause、orClause、minShouldMatchClause、
// magicDetector、patterns、textStatistics、xmlScanner（XmlRootExtractor）、java_uri（java.net.URI）。
//
// 与 Java 的对照结果由 testdata 下的用例表保证，用例由 output/go/tika-probe 里的 Java 探针实跑生成；
// 另有差分模糊测试（fuzz_test.go，设置 TIKA_FUZZ_DIR 后运行）对随机 XML 序言、文件名和变异过的语料逐条比对。
//
// 已知局限（都只影响畸形输入，用例表里没有差异）：
//   - XML 根元素由手写的序言解析器提取（xml_root.go），近似 JDK 内置 Xerces 的致命错误与分块读取行为：
//     UCS-4 与 EBCDIC 起始的文档一律视为取不到根元素；GBK、Big5、Shift_JIS、EUC 声明的文档只按
//     「前导字节加尾字节为一个汉字」近似解码；XML 1.0 的名字字符表取自 JDK 的 XMLChar，XML 1.1 取第 5 版区间。
//   - 非法 UTF-8 的惰性解码阈值（前 4 个字符内的非法字节立即失败，其后推进到才失败）由探针标定，未还原 Xerces 的缓冲细节；
//     差分模糊测试对数十万条随机 XML 文档仍有 2 例不一致：根元素之后紧跟非法字节且文档带 DOCTYPE 内部实体，
//     以及 XML 1.1 加内部实体引用。
//   - 序言解析器只记录内部子集里的实体以判断语法，不展开实体、不应用 ATTLIST 默认属性。合法 UTF-8 的普通 SVG 已与
//     固定 Tika 实测一致：字面 xmlns 为 image/svg+xml；ATTLIST 默认 xmlns、内部实体提供 xmlns、只带
//     `<!DOCTYPE svg>` 的字面 xmlns 两侧都是 text/plain。其它 DTD 写法未逐一实跑。
//   - Java 正则里 RE2 不支持的构造：反向引用与环视（x-ms-owner、x-dbf 两条 magic）手写等价实现，`\b` 只支持
//     出现在整条正则末尾（graphviz 的三条 magic）；换成新的 tika-mimetypes.xml 时需要重新核对（TestModelDump 会报警）。
//   - 大小写转换、空白字符判定用 Go 的 Unicode 表，与 Java 17 的 Unicode 版本不同时，仅在极少数新增字符上有差异。
//   - Java 的 MimeTypes.forName 会把未知类型登记进全局表，Extension 不做这件事（不影响任何识别结果）。
package filetype

import (
	"bytes"
	"io"
	"strings"
	"unicode"
)

// OctetStream 是无法识别时的兜底类型，对应 MimeTypes.OCTET_STREAM。
const OctetStream = "application/octet-stream"

// DetectLimit 对应 FileTypeUtils.DETECT_LIMIT：通过流探测类型时最多读取的头部字节数。
const DetectLimit = 256 * 1024

// Detect 对应 FileTypeUtils#getMineType(byte[] data, String name)：先按内容识别，name 非 nil 时再把文件名当线索细分。
// name 为 nil 等价于 Java 的 `tika.detect(data)`，否则是 `tika.detect(data, name)`；name 不是纯文件名而是路径、
// URL 或带 `#` `?` `%` 的字符串时，按 java.net.URI 的规则解析后取最后一段。
// 内部出错（Java 里捕获异常与 LinkageError 的分支）时退回只按文件名识别，见 DetectByName。无法识别返回 OctetStream。
func Detect(data []byte, name *string) (mimeType string) {
	defer func() {
		if recover() != nil {
			mimeType = DetectByName(deref(name))
		}
	}()
	m, err := getDefaultMimeTypes()
	if err != nil {
		return DetectByName(deref(name))
	}
	var resource *string
	if name != nil {
		n := toJavaString(*name)
		resource = &n
	}
	return m.detect(data, resource).String()
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// toJavaString 把可能含非法 UTF-8 的 Go 字符串规整成 Java 字符串的等价物：每个非法字节变成 U+FFFD。
func toJavaString(s string) string {
	return string([]rune(s))
}

// DetectReader 对应 FileTypeUtils#getMineType(InputStream, String)：读取 r 的头部最多 256KB 用于识别，
// 返回的 io.Reader 仍然产出完整内容（已读的头部加上 r 的剩余部分），调用方应改用它继续读取。
// 与 Java 一致，读取失败直接返回错误，不退回按文件名识别，否则后续输出的内容会缺失头部；
// 此时返回的 io.Reader 仍包含已读到的头部，但调用方不应再使用。
func DetectReader(r io.Reader, name *string) (string, io.Reader, error) {
	head, err := io.ReadAll(io.LimitReader(r, DetectLimit))
	rest := io.MultiReader(bytes.NewReader(head), r)
	if err != nil {
		return "", rest, err
	}
	return Detect(head, name), rest, nil
}

// DetectByName 对应 FileTypeUtils#getMineType(String name) 与 detectByName：只按文件名（扩展名、整名、glob）识别。
// 空白名字（hutool StrUtil.isBlank）返回 OctetStream；这里不做 URI 解析，名字原样参与匹配，先精确后小写。
func DetectByName(name string) string {
	if isBlank(name) {
		return OctetStream
	}
	m, err := getDefaultMimeTypes()
	if err != nil {
		return OctetStream
	}
	return m.getMimeTypeByName(toJavaString(name)).name()
}

// Extension 对应 FileTypeUtils#getExtension：返回 mimeType 登记的第一个扩展名（含点，如 ".pdf"）。
// 类型未登记、没有扩展名或格式非法时返回空串（Java 在非法格式时记录警告并返回 null）。别名按规范类型查找，
// 大小写不敏感，带参数的类型（`text/plain; charset=utf-8`）因为不在登记表里返回空串。
func Extension(mimeType string) string {
	m, err := getDefaultMimeTypes()
	if err != nil {
		return ""
	}
	t, err := m.forName(mimeType)
	if err != nil {
		return ""
	}
	return t.getExtension()
}

// IsImage 对应 FileTypeUtils#isImage：以 "image/" 开头（区分大小写）。
func IsImage(mimeType string) bool {
	return strings.HasPrefix(mimeType, "image/")
}

// IsScriptable 对应 FileTypeUtils#isScriptable：同源直接打开时可能执行脚本的类型，
// 包含 svg 或 html（忽略大小写），或以 xml 结尾（忽略大小写）。openxmlformats 的 document、sheet 等不属于此类。
func IsScriptable(mimeType string) bool {
	lower := strings.ToLower(mimeType)
	return strings.Contains(lower, "svg") || strings.Contains(lower, "html") || strings.HasSuffix(lower, "xml")
}

// isBlank 对应 hutool StrUtil.isBlank（5.8.x）：空串或全部是空白字符。空白字符按 hutool CharUtil.isBlankChar：
// Character.isWhitespace、Character.isSpaceChar，以及 U+FEFF、U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
func isBlank(s string) bool {
	for _, r := range toJavaString(s) {
		if !isBlankChar(r) {
			return false
		}
	}
	return true
}

func isBlankChar(r rune) bool {
	return isJavaWhitespace(r) || unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp) ||
		r == 0xFEFF || r == 0x202A || r == 0x0000 || r == 0x3164 || r == 0x2800 || r == 0x200C || r == 0x180E
}

// isJavaWhitespace 对应 Character.isWhitespace：空格分隔符（不含不间断空格 U+00A0、U+2007、U+202F）、
// 行与段分隔符，以及 \t \n \u000B \f \r 和 \u001C-\u001F。
func isJavaWhitespace(r rune) bool {
	switch r {
	case '\t', '\n', 0x0B, '\f', '\r', 0x1C, 0x1D, 0x1E, 0x1F:
		return true
	case 0x00A0, 0x2007, 0x202F:
		return false
	}
	return unicode.In(r, unicode.Zs, unicode.Zl, unicode.Zp)
}
