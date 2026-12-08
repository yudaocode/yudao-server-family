/**
 * 按内容和文件名识别文件类型，对应 Java 的 FileTypeUtils（底层是 Apache Tika 3.3.1 的 tika-core）。
 *
 * Tika 的 Java 侧只有 tika-core（没有 tika-parsers，也没有额外的 Detector 服务），`new Tika()` 的 DefaultDetector
 * 退化为 MimeTypes：先按 magic 字节和 XML 根元素识别，再把文件名当线索细分。本模块用标准库移植了这条路径，
 * 并读取 tika-core 里同一份 tika-mimetypes.xml（原样放在 resources/tika，见同目录 NOTICE）。内部模型的命名与 Tika 一一对应：
 * MimeTypes、MimeType、MediaType、MediaTypeRegistry、Magic、MagicMatch、AndClause、OrClause、MinShouldMatchClause、
 * MagicDetector、Patterns、TextStatistics、XmlScanner（XmlRootExtractor）、java-uri（java.net.URI）。
 *
 * 与 Java 的对照结果由 testdata 下的用例表保证，用例由 Go 版（go/internal/infra/file/filetype）沿用的 Java 探针
 * （JDK 17 + tika-core 3.3.1 + hutool-core）实跑生成；Go 版另有差分模糊测试（fuzz_test.go，设置 TIKA_FUZZ_DIR 后运行），
 * 这里没有移植。
 *
 * 已知局限（都只影响畸形输入，用例表里没有差异）：
 *   - XML 根元素由手写的序言解析器提取（xml-root.ts），近似 JDK 内置 Xerces 的致命错误与分块读取行为：
 *     UCS-4 与 EBCDIC 起始的文档一律视为取不到根元素；GBK、Big5、Shift_JIS、EUC 声明的文档只按
 *     「前导字节加尾字节为一个汉字」近似解码；XML 1.0 的名字字符表取自 JDK 的 XMLChar，XML 1.1 取第 5 版区间。
 *   - 非法 UTF-8 的惰性解码阈值（前 4 个字符内的非法字节立即失败，其后推进到才失败）由探针标定，未还原 Xerces 的缓冲细节；
 *     差分模糊测试对数十万条随机 XML 文档仍有 2 例不一致：根元素之后紧跟非法字节且文档带 DOCTYPE 内部实体，
 *     以及 XML 1.1 加内部实体引用。
 *   - 序言解析器只记录内部子集里的实体以判断语法，不展开实体、不应用 ATTLIST 默认属性。合法 UTF-8 的普通 SVG 已与
 *     固定 Tika 实测一致：字面 xmlns 为 image/svg+xml；ATTLIST 默认 xmlns、内部实体提供 xmlns、只带
 *     `<!DOCTYPE svg>` 的字面 xmlns 两侧都是 text/plain。其它 DTD 写法未逐一实跑。
 *   - Java 正则翻译成 JS 正则（java-regex.ts）：反向引用与环视（x-ms-owner、x-dbf 两条 magic）仍手写等价实现，
 *     `\b` 只支持出现在整条正则末尾（graphviz 的三条 magic）；换成新的 tika-mimetypes.xml 时需要重新核对
 *     （dump.spec.ts 的模型校验和会报警）。
 *   - 大小写转换、空白字符判定用 V8 的 Unicode 表，与 Java 17 的 Unicode 版本不同时，仅在极少数新增字符上有差异。
 *   - 文件名是 JS 字符串（UTF-16），与 Java 的 String 一致；Go 版里「非法 UTF-8 字节变成 U+FFFD」在这里不会出现，
 *     孤立代理项按 Java 的做法原样保留。
 *   - Java 的 MimeTypes.forName 会把未知类型登记进全局表，extension 不做这件事（不影响任何识别结果）。
 *   - 没有移植 Go 版的 DetectReader：调用方自己读取头部最多 DETECT_LIMIT 字节再调用 detect。
 */
import { getDefaultMimeTypes } from './mime-types.js';

/** 无法识别时的兜底类型，对应 MimeTypes.OCTET_STREAM。 */
export const OCTET_STREAM = 'application/octet-stream';

/** 对应 FileTypeUtils.DETECT_LIMIT：通过流探测类型时最多读取的头部字节数。 */
export const DETECT_LIMIT = 256 * 1024;

/**
 * 对应 FileTypeUtils#getMineType(byte[] data, String name)：先按内容识别，name 非 null 时再把文件名当线索细分。
 * name 为 null 等价于 Java 的 `tika.detect(data)`，否则是 `tika.detect(data, name)`；name 不是纯文件名而是路径、
 * URL 或带 `#` `?` `%` 的字符串时，按 java.net.URI 的规则解析后取最后一段。
 * 内部出错（Java 里捕获异常与 LinkageError 的分支）时退回只按文件名识别，见 detectByName。无法识别返回 OCTET_STREAM。
 */
export function detect(data: Uint8Array, name: string | null): string {
  try {
    return getDefaultMimeTypes().detect(data, name).toString();
  } catch {
    return detectByName(name ?? '');
  }
}

/**
 * 对应 FileTypeUtils#getMineType(String name) 与 detectByName：只按文件名（扩展名、整名、glob）识别。
 * 空白名字（hutool StrUtil.isBlank）返回 OCTET_STREAM；这里不做 URI 解析，名字原样参与匹配，先精确后小写。
 */
export function detectByName(name: string): string {
  if (isBlank(name)) return OCTET_STREAM;
  try {
    return getDefaultMimeTypes().getMimeTypeByName(name).name();
  } catch {
    return OCTET_STREAM;
  }
}

/**
 * 对应 FileTypeUtils#getExtension：返回 mimeType 登记的第一个扩展名（含点，如 ".pdf"）。
 * 类型未登记、没有扩展名或格式非法时返回空串（Java 在非法格式时记录警告并返回 null）。别名按规范类型查找，
 * 大小写不敏感，带参数的类型（`text/plain; charset=utf-8`）因为不在登记表里返回空串。
 */
export function extension(mimeType: string): string {
  try {
    return getDefaultMimeTypes().forName(mimeType).getExtension();
  } catch {
    return '';
  }
}

/** 对应 FileTypeUtils#isImage：以 "image/" 开头（区分大小写）。 */
export function isImage(mimeType: string): boolean {
  return mimeType.startsWith('image/');
}

/**
 * 对应 FileTypeUtils#isScriptable：同源直接打开时可能执行脚本的类型，
 * 包含 svg 或 html（忽略大小写），或以 xml 结尾（忽略大小写）。openxmlformats 的 document、sheet 等不属于此类。
 */
export function isScriptable(mimeType: string): boolean {
  const lower = mimeType.toLowerCase();
  return lower.includes('svg') || lower.includes('html') || lower.endsWith('xml');
}

const JAVA_SPACE_CHAR = /^[\p{Zs}\p{Zl}\p{Zp}]$/u;

/**
 * 对应 hutool StrUtil.isBlank（5.8.x）：空串或全部是空白字符。空白字符按 hutool CharUtil.isBlankChar：
 * Character.isWhitespace、Character.isSpaceChar，以及 U+FEFF、U+202A、U+0000、U+3164、U+2800、U+200C、U+180E。
 */
export function isBlank(s: string): boolean {
  for (let i = 0; i < s.length; i++) {
    if (!isBlankChar(s.charCodeAt(i))) return false;
  }
  return true;
}

function isBlankChar(c: number): boolean {
  return (
    isJavaWhitespace(c) ||
    JAVA_SPACE_CHAR.test(String.fromCharCode(c)) ||
    c === 0xfeff || c === 0x202a || c === 0x0000 || c === 0x3164 || c === 0x2800 || c === 0x200c || c === 0x180e
  );
}

/**
 * 对应 Character.isWhitespace：空格分隔符（不含不间断空格 U+00A0、U+2007、U+202F）、
 * 行与段分隔符，以及 \t \n \u000B \f \r 和 \u001C-\u001F。
 */
function isJavaWhitespace(c: number): boolean {
  if ((c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x1f)) return true;
  if (c === 0x00a0 || c === 0x2007 || c === 0x202f) return false;
  return JAVA_SPACE_CHAR.test(String.fromCharCode(c));
}
