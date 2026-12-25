/**
 * multipart 部件的 Content-Disposition（同 Go framework/web/disposition.go、spring_disposition.go）：
 *
 * - Tomcat 10.1.55 FileUploadBase#getFieldName、#getFileName（ParameterParser、RFC 2231、RFC 2047）认定表单部件与文件部件；
 * - Spring 6.2.19 ContentDisposition#parse 判断能否解析（不能时整个请求 MultipartException）并取 MultipartFile 的原文件名。
 *
 * 字符集只支持 UTF-8、ISO-8859-1、US-ASCII 及其别名（固定 JDK 17 的 `Charset#aliases()`）；Java 能解码的其它字符集
 * （如 GBK）这里保留原值（nodejs/AGENTS.md 第 13 节）。
 */
import { isJavaWhitespace, javaTrim } from '../../common/util/string/string.js';

/** Tomcat 认定的表单部件：name 与（文件部件的）filename 已按 String#trim 去掉首尾 <= U+0020 的字符。 */
export interface FormDataPart {
  readonly name: string;
  readonly filename: string;
  readonly isFile: boolean;
}

/**
 * Tomcat FileUploadBase#getFieldName、#getFileName：只有以 `form-data` 开头（不区分大小写，前缀匹配）且带 `name` 参数
 * （有值）的部件是表单部件，否则为 null（Tomcat 跳过，不是参数也不是文件，不计部件数）；带 `filename` 参数（包括没有值、
 * 空值）时是文件部件。
 */
export function formDataPart(disposition: string): FormDataPart | null {
  if (!disposition.toLowerCase().startsWith('form-data')) {
    return null;
  }
  const params = tomcatParams(disposition);
  const value = params.get('name');
  if (value === undefined || value === null) {
    return null;
  }
  const name = javaTrim(value);
  if (!params.has('filename')) {
    return { name, filename: '', isFile: false };
  }
  const file = params.get('filename');
  return { name, filename: file === null || file === undefined ? '' : javaTrim(file), isFile: true };
}

/**
 * Tomcat ParameterParser#parse(text, ';')，setLowerCaseNames(true)：名称到 `=` 或 `;` 为止，值到不在引号内的 `;` 为止
 * （`\` 转义引号，转义符原样保留）；名称、值按 Character#isWhitespace 去掉首尾空白，值首尾都是 `"` 时去掉这对引号，
 * 空串视为没有值（null）；名称以 `*` 结尾时按 RFC 2231 解码值并去掉 `*`，否则按 RFC 2047 解码（字符集不支持时保留原值）；
 * 名称转小写，同名参数后出现的覆盖先出现的；没有 `=` 的名称值为 null（`containsKey` 为真）。
 */
export function tomcatParams(text: string): Map<string, string | null> {
  const chars = Array.from(text);
  const params = new Map<string, string | null>();
  const token = (from: number, to: number, quoted: boolean): string | null => {
    let i1 = from;
    let i2 = to;
    while (i1 < i2 && isJavaWhitespace(chars[i1]!.codePointAt(0)!)) {
      i1++;
    }
    while (i2 > i1 && isJavaWhitespace(chars[i2 - 1]!.codePointAt(0)!)) {
      i2--;
    }
    if (quoted && i2 - i1 >= 2 && chars[i1] === '"' && chars[i2 - 1] === '"') {
      i1++;
      i2--;
    }
    return i2 <= i1 ? null : chars.slice(i1, i2).join('');
  };
  let pos = 0;
  while (pos < chars.length) {
    let start = pos;
    while (pos < chars.length && chars[pos] !== '=' && chars[pos] !== ';') {
      pos++;
    }
    const name = token(start, pos, false);
    let value: string | null = null;
    if (pos < chars.length && chars[pos] === '=') {
      pos++;
      start = pos;
      let quoted = false;
      let escaped = false;
      while (pos < chars.length) {
        const ch = chars[pos];
        if (!quoted && ch === ';') {
          break;
        }
        if (!escaped && ch === '"') {
          quoted = !quoted;
        }
        escaped = !escaped && ch === '\\';
        pos++;
      }
      value = token(start, pos, true);
      if (value !== null) {
        const decoded = name !== null && name.endsWith('*') ? rfc2231Decode(value) : mimeDecodeText(value);
        if (decoded !== null) {
          value = decoded;
        }
      }
    }
    if (pos < chars.length && chars[pos] === ';') {
      pos++;
    }
    if (name !== null) {
      params.set((name.endsWith('*') ? name.slice(0, -1) : name).toLowerCase(), value);
    }
  }
  return params;
}

/**
 * RFC2231Utility#decodeText：`字符集'语言'百分号编码`；没有两个 `'` 时原样返回。百分号后的非十六进制字符按 0 处理，
 * 结尾不完整的 `%` 序列丢弃，其它字符取 UTF-16 码元的低 8 位（与 Tomcat 一致）。字符集不支持时为 null（保留原值）。
 */
export function rfc2231Decode(text: string): string | null {
  const first = text.indexOf("'");
  if (first < 0) {
    return text;
  }
  const second = text.indexOf("'", first + 1);
  if (second < 0) {
    return text;
  }
  const encoded = text.slice(second + 1);
  const data: number[] = [];
  for (let i = 0; i < encoded.length; ) {
    const unit = encoded.charCodeAt(i);
    i++;
    if (unit !== 0x25) {
      data.push(unit & 0xff);
      continue;
    }
    if (i > encoded.length - 2) {
      break;
    }
    data.push((hexNibble(encoded.charCodeAt(i)) << 4) | hexNibble(encoded.charCodeAt(i + 1)));
    i += 2;
  }
  return decodeCharset(Buffer.from(data), text.slice(0, first));
}

function hexNibble(unit: number): number {
  const c = unit & 0x7f;
  if (c >= 0x30 && c <= 0x39) {
    return c - 0x30;
  }
  if (c >= 0x61 && c <= 0x66) {
    return c - 0x61 + 10;
  }
  if (c >= 0x41 && c <= 0x46) {
    return c - 0x41 + 10;
  }
  return 0;
}

/** 编码字格式不对（当普通词）。 */
const NOT_ENCODED_WORD = Symbol('notEncodedWord');
/** 编码或字符集不支持（整个值保留原文）。 */
const UNSUPPORTED = Symbol('unsupported');

function isMimeSpace(c: string): boolean {
  return c === ' ' || c === '\t' || c === '\r' || c === '\n';
}

/**
 * Tomcat MimeUtility#decodeText：含 `=?` 时按空白（空格、制表、回车、换行）切词，`=?` 开头的词按 RFC 2047 解码；
 * 相邻两个编码字之间的空白丢弃，其它空白保留。编码字格式不对时当普通词；编码不支持或解码失败时为 null（保留原值）。
 */
export function mimeDecodeText(text: string): string | null {
  if (!text.includes('=?')) {
    return text;
  }
  let out = '';
  let startSpace = -1;
  let endSpace = -1;
  let previousEncoded = false;
  for (let offset = 0; offset < text.length; ) {
    if (isMimeSpace(text[offset]!)) {
      startSpace = offset;
      while (offset < text.length) {
        if (!isMimeSpace(text[offset]!)) {
          endSpace = offset;
          break;
        }
        offset++;
      }
      continue;
    }
    const wordStart = offset;
    while (offset < text.length && !isMimeSpace(text[offset]!)) {
      offset++;
    }
    const word = text.slice(wordStart, offset);
    if (word.startsWith('=?')) {
      const decoded = decodeEncodedWord(word);
      if (decoded === UNSUPPORTED) {
        return null;
      }
      if (decoded !== NOT_ENCODED_WORD) {
        if (!previousEncoded && startSpace !== -1) {
          out += text.slice(startSpace, endSpace);
          startSpace = -1;
        }
        previousEncoded = true;
        out += decoded;
        continue;
      }
    }
    if (startSpace !== -1) {
      out += text.slice(startSpace, endSpace);
      startSpace = -1;
    }
    previousEncoded = false;
    out += word;
  }
  return out;
}

/** MimeUtility#decodeWord：`=?字符集?B 或 Q?编码文本?=`，`?=` 之后的字符忽略。 */
function decodeEncodedWord(word: string): string | typeof NOT_ENCODED_WORD | typeof UNSUPPORTED {
  const charsetEnd = word.indexOf('?', 2);
  if (charsetEnd < 0) {
    return NOT_ENCODED_WORD;
  }
  const encodingEnd = word.indexOf('?', charsetEnd + 1);
  if (encodingEnd < 0) {
    return NOT_ENCODED_WORD;
  }
  const textEnd = word.indexOf('?=', encodingEnd + 1);
  if (textEnd < 0) {
    return NOT_ENCODED_WORD;
  }
  const encoded = word.slice(encodingEnd + 1, textEnd);
  if (encoded === '') {
    return '';
  }
  let data: Buffer | null;
  switch (word.slice(charsetEnd + 1, encodingEnd)) {
    case 'B':
      data = strictBase64(encoded);
      break;
    case 'Q':
      data = quotedPrintableDecode(encoded);
      break;
    default:
      return UNSUPPORTED;
  }
  if (data === null) {
    return UNSUPPORTED;
  }
  let charset = word.slice(2, charsetEnd).toLowerCase();
  if (charset === 'utf-8' || charset === 'utf8') {
    charset = 'utf-8';
  } else if (charset === 'us-ascii' || charset === 'x-us-ascii') {
    // MimeUtility 的 MIME2JAVA 把 us-ascii 映射成 ISO-8859-1
    charset = 'iso-8859-1';
  }
  return decodeCharset(data, charset) ?? UNSUPPORTED;
}

/**
 * Base64 解码（同 Go：长度是 4 的倍数时按带填充的标准编码，否则按不带填充的编码）；字符不合法、填充位置不对时为 null。
 */
function strictBase64(text: string): Buffer | null {
  const padded = text.length % 4 === 0;
  const pattern = padded ? /^[A-Za-z0-9+/]*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/ : /^[A-Za-z0-9+/]*$/;
  if (!pattern.test(text) || (!padded && text.length % 4 === 1)) {
    return null;
  }
  return Buffer.from(text, 'base64');
}

/** Tomcat QuotedPrintableDecoder：`_` 为空格，`=XX` 为一个字节，`=\r\n` 为软换行；非 ASCII 字符先按 US-ASCII 编码成 `?`。 */
function quotedPrintableDecode(text: string): Buffer | null {
  const data = Array.from(text, (ch) => {
    const code = ch.codePointAt(0)!;
    return code >= 0x80 ? 0x3f : code;
  });
  const out: number[] = [];
  for (let i = 0; i < data.length; ) {
    const c = data[i]!;
    i++;
    if (c === 0x5f) {
      out.push(0x20);
    } else if (c === 0x3d) {
      if (i + 1 >= data.length) {
        return null;
      }
      const b1 = data[i]!;
      const b2 = data[i + 1]!;
      i += 2;
      if (b1 === 0x0d) {
        if (b2 !== 0x0a) {
          return null;
        }
        continue;
      }
      const h1 = hexValue(b1);
      const h2 = hexValue(b2);
      if (h1 < 0 || h2 < 0) {
        return null;
      }
      out.push((h1 << 4) | h2);
    } else {
      out.push(c);
    }
  }
  return Buffer.from(out);
}

function hexValue(c: number): number {
  if (c >= 0x30 && c <= 0x39) {
    return c - 0x30;
  }
  if (c >= 0x61 && c <= 0x66) {
    return c - 0x61 + 10;
  }
  if (c >= 0x41 && c <= 0x46) {
    return c - 0x41 + 10;
  }
  return -1;
}

export type CharsetFamily = 'UTF-8' | 'ISO-8859-1' | 'US-ASCII';

/** 字符集名（ASCII 不区分大小写）对应的规范名，只认这三个字符集，名称与别名按固定 JDK 17（17.0.17）的全表。 */
export function charsetFamily(charset: string): CharsetFamily | null {
  if ([...charset].some((ch) => ch.charCodeAt(0) > 0x7f)) {
    return null;
  }
  switch (charset.toLowerCase()) {
    case 'utf-8':
    case 'utf8':
    case 'unicode-1-1-utf-8':
      return 'UTF-8';
    case 'iso-8859-1':
    case '819':
    case '8859_1':
    case 'ibm-819':
    case 'ibm819':
    case 'iso8859-1':
    case 'iso8859_1':
    case 'iso_8859-1':
    case 'iso_8859-1:1987':
    case 'iso_8859_1':
    case 'cp819':
    case 'csisolatin1':
    case 'iso-ir-100':
    case 'l1':
    case 'latin1':
      return 'ISO-8859-1';
    case 'us-ascii':
    case '646':
    case 'ansi_x3.4-1968':
    case 'ansi_x3.4-1986':
    case 'ascii':
    case 'ibm367':
    case 'iso646-us':
    case 'iso_646.irv:1991':
    case 'ascii7':
    case 'cp367':
    case 'csascii':
    case 'default':
    case 'iso-ir-6':
    case 'iso_646.irv:1983':
    case 'us':
      return 'US-ASCII';
    default:
      return null;
  }
}

/** `new String(bytes, 字符集名)`，只支持三个字符集及其别名；其它字符集为 null。 */
export function decodeCharset(data: Uint8Array, charset: string): string | null {
  switch (charsetFamily(charset)) {
    case 'UTF-8':
      return javaUtf8(data);
    case 'ISO-8859-1':
      return Buffer.from(data).toString('latin1');
    case 'US-ASCII':
      return Array.from(data, (b) => (b >= 0x80 ? '�' : String.fromCharCode(b))).join('');
    default:
      return null;
  }
}

/**
 * `new String(bytes, UTF_8)`：非法序列的最大有效前缀替换为一个 U+FFFD。与 WHATWG 解码器只差代理码的编码
 * （`ED A0..BF`，后面可再跟一个 `80..BF`）：JDK 整段替换为一个，WHATWG 每个字节各一个，所以先把整段换成一个非法字节。
 */
export function javaUtf8(data: Uint8Array): string {
  return new TextDecoder('utf-8', { ignoreBOM: true }).decode(mergeSurrogateBytes(data));
}

function mergeSurrogateBytes(data: Uint8Array): Uint8Array {
  const isSurrogate = (i: number): boolean => data[i] === 0xed && data[i + 1]! >= 0xa0 && data[i + 1]! <= 0xbf;
  let read = data.indexOf(0xed);
  while (read >= 0 && !isSurrogate(read)) {
    read = data.indexOf(0xed, read + 1);
  }
  if (read < 0) {
    return data;
  }
  const out = Uint8Array.from(data);
  let length = read;
  while (read < data.length) {
    if (isSurrogate(read)) {
      out[length++] = 0xff;
      read += data[read + 2]! >= 0x80 && data[read + 2]! <= 0xbf ? 3 : 2;
    } else {
      out[length++] = data[read++]!;
    }
  }
  return out.subarray(0, length);
}

// ---- Spring 6.2.19 ContentDisposition ----

/** Spring ContentDisposition 识别 RFC 2047 编码字的两条正则。 */
const SPRING_BASE64_WORD = /=\?([0-9a-zA-Z_-]+)\?B\?([+/0-9a-zA-Z]+=*)\?=/g;
const SPRING_QP_WORD = /=\?([0-9a-zA-Z_-]+)\?Q\?([!->@-~]+)\?=/g;

/**
 * 部件的 Content-Disposition 能否被 Spring ContentDisposition#parse 解析（只判断会抛异常的情形）：按不在引号内的 `;`
 * 切分、trim 后跳过空段，类型之后的每一段必须含 `=`；值以 `"` 开头时必须还有结尾的 `"`；`size` 必须是 long；
 * `filename*` 的字符集只能是 UTF-8 或 ISO-8859-1，值里只能有 attr-char 与合法的 `%XX`；先于 `filename*` 出现的
 * `filename` 以 `=?` 开头时编码字必须能解码。编码字里 JDK 不支持的字符集名按支持处理（Java 会报错）。
 */
export function springDispositionValid(header: string): boolean {
  const parts = springTokenize(header);
  let filenameSet = false;
  for (const part of parts.slice(1)) {
    const eq = part.indexOf('=');
    if (eq < 0) {
      return false;
    }
    const attribute = springAttribute(part.slice(0, eq));
    let value = part.slice(eq + 1);
    if (value.startsWith('"') && part.endsWith('"')) {
      if (eq + 2 > part.length - 1) {
        return false;
      }
      value = part.slice(eq + 2, part.length - 1);
    }
    if (attribute === 'filename*') {
      if (!rfc5987Valid(value)) {
        return false;
      }
      filenameSet = true;
    } else if (attribute === 'filename' && !filenameSet) {
      if (value.startsWith('=?') && !encodedWordsValid(value)) {
        return false;
      }
      filenameSet = true;
    } else if (attribute === 'size' && !isJavaLong(value)) {
      return false;
    }
  }
  return true;
}

function isJavaLong(value: string): boolean {
  if (!/^[+-]?\d+$/.test(value)) {
    return false;
  }
  const n = BigInt(value);
  return n >= -(2n ** 63n) && n < 2n ** 63n;
}

/** ContentDisposition#tokenize：第一段是类型，其余按不在引号内的 `;` 切分并 trim，空段跳过。 */
function springTokenize(header: string): string[] {
  let index = header.indexOf(';');
  if (index < 0) {
    return [javaTrim(header)];
  }
  const parts = [javaTrim(header.slice(0, index))];
  while (index < header.length) {
    let next = index + 1;
    let quoted = false;
    let escaped = false;
    while (next < header.length) {
      const ch = header[next];
      if (ch === ';' && !quoted) {
        break;
      }
      if (!escaped && ch === '"') {
        quoted = !quoted;
      }
      escaped = !escaped && ch === '\\';
      next++;
    }
    const part = javaTrim(header.slice(index + 1, next));
    if (part !== '') {
      parts.push(part);
    }
    index = next;
  }
  return parts;
}

/** `filename*` 的值能否解码（decodeRfc5987Filename）。 */
function rfc5987Valid(value: string): boolean {
  let encoded = value;
  const first = value.indexOf("'");
  if (first >= 0) {
    const second = value.indexOf("'", first + 1);
    if (second >= 0) {
      const family = charsetFamily(javaTrim(value.slice(0, first)));
      if (family !== 'UTF-8' && family !== 'ISO-8859-1') {
        return false;
      }
      encoded = value.slice(second + 1);
    }
  }
  for (let i = 0; i < encoded.length; ) {
    const ch = encoded[i]!;
    if (rfc5987AttrChar(ch)) {
      i++;
    } else if (ch === '%' && i < encoded.length - 2) {
      if (javaParseHex(encoded.slice(i + 1, i + 3)) === null) {
        return false;
      }
      i += 3;
    } else {
      // 非 ASCII 字符按字符集取字节后都不是 attr-char，同样报错
      return false;
    }
  }
  return true;
}

/** Integer#parseInt(两个字符, 16)：可带一个正负号（`-1` 为 -1），不合法时为 null。 */
function javaParseHex(text: string): number | null {
  return /^[+-]?[0-9a-fA-F]+$/.test(text) ? Number.parseInt(text, 16) : null;
}

function rfc5987AttrChar(c: string): boolean {
  return /^[0-9a-zA-Z!#$&+\-.^_`|~]$/.test(c);
}

/** 以 `=?` 开头的 filename：先找 Base64 编码字，没有再找 quoted-printable 编码字，都没有时原样取值。 */
function encodedWordsValid(value: string): boolean {
  const words = [...value.matchAll(SPRING_BASE64_WORD)];
  if (words.length > 0) {
    return words.every((word) => javaCharsetName(word[1]!) && javaBase64Valid(word[2]!));
  }
  for (const word of value.matchAll(SPRING_QP_WORD)) {
    if (!javaCharsetName(word[1]!)) {
      return false;
    }
    const text = word[2]!;
    for (let i = 0; i < text.length; i++) {
      if (text[i] === '=' && i < text.length - 2) {
        if (hexValue(text.charCodeAt(i + 1)) < 0 || hexValue(text.charCodeAt(i + 2)) < 0) {
          return false;
        }
        i += 2;
      }
    }
  }
  return true;
}

/** Charset#checkName：首字符必须是字母或数字。 */
function javaCharsetName(name: string): boolean {
  return /^[0-9a-zA-Z]/.test(name);
}

/** java.util.Base64 基本解码器能否解码（字符已由正则限定为 Base64 字母表加结尾的 `=`）。 */
function javaBase64Valid(text: string): boolean {
  const data = text.replace(/=+$/, '');
  const pads = text.length - data.length;
  switch (data.length % 4) {
    case 0:
      return pads === 0;
    case 1:
      return false;
    case 2:
      return pads === 0 || pads === 2;
    default:
      return pads === 0 || pads === 1;
  }
}

/** ContentDisposition#parse 的属性名：`=` 之前的原文（不 trim）只把 ASCII 字母转小写（只用来与几个 ASCII 名比较）。 */
function springAttribute(name: string): string {
  return name.replace(/[A-Z]/g, (c) => c.toLowerCase());
}

/**
 * Spring ContentDisposition#parse(header).getFilename()：StandardMultipartHttpServletRequest 按它区分文件部件（非 null）
 * 与参数，并作为 MultipartFile#getOriginalFilename()。`filename*` 总是覆盖之前的文件名（RFC 5987 解码）；`filename`
 * 只在还没有文件名时取：以 `=?` 开头时按编码字解码，含 `\` 时按引号对解码，否则原样；值不 trim。都没有时为 null。
 */
export function springFilename(header: string): string | null {
  let filename: string | null = null;
  for (const part of springTokenize(header).slice(1)) {
    const eq = part.indexOf('=');
    if (eq < 0) {
      continue;
    }
    const attribute = springAttribute(part.slice(0, eq));
    let value = part.slice(eq + 1);
    if (value.startsWith('"') && part.endsWith('"') && eq + 2 <= part.length - 1) {
      value = part.slice(eq + 2, part.length - 1);
    }
    if (attribute === 'filename*') {
      filename = springRfc5987(value);
    } else if (attribute === 'filename' && filename === null) {
      filename = value.startsWith('=?') ? springEncodedWords(value) : value.includes('\\') ? springQuotedPairs(value) : value;
    }
  }
  return filename;
}

/** ContentDisposition#decodeRfc5987Filename：没有两个 `'` 时按 US-ASCII；`%XX` 按 Integer#parseInt(16) 取低 8 位。 */
function springRfc5987(value: string): string {
  let charset = 'US-ASCII';
  let encoded = value;
  const first = value.indexOf("'");
  if (first >= 0) {
    const second = value.indexOf("'", first + 1);
    if (second >= 0) {
      charset = charsetFamily(javaTrim(value.slice(0, first))) ?? '';
      encoded = value.slice(second + 1);
    }
  }
  const data: number[] = [];
  for (let i = 0; i < encoded.length; ) {
    if (encoded[i] === '%' && i < encoded.length - 2) {
      data.push((javaParseHex(encoded.slice(i + 1, i + 3)) ?? 0) & 0xff);
      i += 3;
      continue;
    }
    const codePoint = encoded.codePointAt(i)!;
    const ch = String.fromCodePoint(codePoint);
    data.push(...Buffer.from(ch, 'utf8'));
    i += ch.length;
  }
  return decodeCharset(Buffer.from(data), charset) ?? '';
}

/**
 * 以 `=?` 开头的 filename：Base64 编码字全部解码后拼接；没有时 quoted-printable 编码字（`_` 为空格，`=XX` 为一个字节，
 * 末尾不足两个字符的 `=` 原样）全部解码后拼接；都没有时原值。任一编码字的字符集不支持时返回原值。
 */
function springEncodedWords(value: string): string {
  const base64Words = [...value.matchAll(SPRING_BASE64_WORD)];
  if (base64Words.length > 0) {
    let out = '';
    for (const word of base64Words) {
      const decoded = decodeCharset(Buffer.from(word[2]!.replace(/=+$/, ''), 'base64'), word[1]!);
      if (decoded === null) {
        return value;
      }
      out += decoded;
    }
    return out;
  }
  const words = [...value.matchAll(SPRING_QP_WORD)];
  if (words.length === 0) {
    return value;
  }
  let out = '';
  for (const word of words) {
    const text = word[2]!;
    const data: number[] = [];
    for (let i = 0; i < text.length; ) {
      if (text[i] === '_') {
        data.push(0x20);
        i++;
      } else if (text[i] === '=' && i < text.length - 2) {
        data.push(((hexValue(text.charCodeAt(i + 1)) << 4) | hexValue(text.charCodeAt(i + 2))) & 0xff);
        i += 3;
      } else {
        data.push(text.charCodeAt(i));
        i++;
      }
    }
    const decoded = decodeCharset(Buffer.from(data), word[1]!);
    if (decoded === null) {
      return value;
    }
    out += decoded;
  }
  return out;
}

/** ContentDisposition#decodeQuotedPairs：`\"`、`\\` 去掉反斜杠，`\` 加其它字符原样，末尾的 `\` 保留。 */
function springQuotedPairs(value: string): string {
  let out = '';
  for (let i = 0; i < value.length; i++) {
    let ch = value[i]!;
    if (ch === '\\' && i + 1 < value.length) {
      i++;
      ch = value[i]!;
      if (ch !== '"' && ch !== '\\') {
        out += '\\';
      }
    }
    out += ch;
  }
  return out;
}
