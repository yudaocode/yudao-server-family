import {
  XML_CHAR_RUNS,
  XML_MASK_NAME,
  XML_MASK_NAME_START,
  XML_MASK_PUB_ID,
} from './xml-char-table.js';

// 本文件对应 Tika 的 XmlRootExtractor：Java 用 JDK 内置的 Xerces SAX 解析器（开启命名空间、实体解析器返回空），
// 读到第一个 startElement 就中止，取其 (namespaceURI, localName)。解析器在序言里遇到任何致命错误
// （格式错误的声明、序言里的文本、未绑定的前缀、重复属性等）都不会产生根元素，结果为空。
//
// Node.js 没有等价的「读到根元素就停」的解析器，这里手写序言与根元素起始标签的解析，错误条件按 Xerces 的行为取舍；
// 字符集处理：BOM、无 BOM 的 UTF-16、`encoding` 声明对 UTF-8 与单字节编码的区分。

/** 序言解析失败：malformed 为真表示字符转换错误（Tika 会把数据截半后重试），否则是普通致命错误。 */
class XmlRootError extends Error {
  constructor(readonly malformed: boolean) {
    super(malformed ? 'filetype: malformed character in xml' : 'filetype: xml fatal error');
  }
}

const fatal = (): XmlRootError => new XmlRootError(false);
const malformedChar = (): XmlRootError => new XmlRootError(true);

/** 根元素的命名空间与本地名。 */
export interface XmlName {
  ns: string;
  local: string;
}

const XML_DECL_ENCODING_PEEK =
  /^<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:"[^"]*"|'[^']*')[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*["']([A-Za-z][A-Za-z0-9._-]*)["']/;

/**
 * encoding 声明里按「ASCII 兼容、逐字节处理」对待的已知编码（Java 都支持）：
 * 根元素名等 ASCII 内容不受影响，非 ASCII 字节通常只出现在注释、属性值里。
 */
const XML_SINGLE_BYTE_ENCODINGS = new Set([
  'us-ascii', 'ascii', 'latin1', 'iso-latin-1', 'l1', 'cp1252', 'cp1251', 'cp1250',
  'koi8-r', 'koi8-u', 'gbk', 'gb2312', 'gb18030', 'big5', 'shift_jis', 'shift-jis', 'sjis', 'euc-jp', 'euc-kr',
  'windows-31j', 'ms932',
]);

const XML_MULTI_BYTE_ENCODINGS = new Set([
  'gbk', 'gb2312', 'gb18030', 'big5', 'shift_jis', 'shift-jis', 'sjis', 'euc-jp', 'euc-kr', 'windows-31j', 'ms932',
]);

const SHIFT_JIS_ENCODINGS = new Set(['shift_jis', 'shift-jis', 'sjis', 'windows-31j', 'ms932']);

const REPLACEMENT_CHAR = 0xfffd;

/**
 * 对应 XmlRootExtractor.extractRootElement(byte[])：
 * 字符转换失败时把数据截成一半重试，直到没有非法字符或数据耗尽。取不到根元素返回 null。
 */
export function extractRootElement(input: Uint8Array): XmlName | null {
  let data = input;
  for (;;) {
    try {
      return extractRootOnce(data);
    } catch (error) {
      if (!(error instanceof XmlRootError)) throw error;
      if (!error.malformed) return null;
      let newLen = Math.floor(data.length / 2);
      if (newLen % 2 === 1) newLen--;
      if (newLen <= 0) return null;
      data = data.subarray(0, newLen);
    }
  }
}

type XmlEncodingKind = 'utf8' | 'utf16le' | 'utf16be' | 'latin1';

/**
 * 近似解码 GBK、Big5、Shift_JIS、EUC 系列：前导字节加合法尾字节得到一个汉字（取 U+4E00，
 * 它是合法的名字字符；非 Shift_JIS 的 A1-A9 前导字节是符号区，取 U+2022），其余高位字节不合法，得到 U+FFFD。
 * 根元素与声明都是 ASCII，只有名字里夹杂的高位字节会受影响。
 */
function decodeXmlMultiByte(body: Uint8Array, enc: string): number[] {
  const shiftJis = SHIFT_JIS_ENCODINGS.has(enc);
  const out: number[] = [];
  for (let i = 0; i < body.length; i++) {
    const b = body[i];
    if (b < 0x80) {
      out.push(b);
      continue;
    }
    let lead = b >= 0x81 && b <= 0xfe;
    if (shiftJis) lead = (b >= 0x81 && b <= 0x9f) || (b >= 0xe0 && b <= 0xfc);
    if (lead && i + 1 < body.length && body[i + 1] >= 0x40 && body[i + 1] !== 0x7f && body[i + 1] !== 0xff) {
      // 前导字节 A1-A9 是符号区（标点、制表符等），不是名字字符
      out.push(!shiftJis && b >= 0xa1 && b <= 0xa9 ? 0x2022 : 0x4e00);
      i++;
      continue;
    }
    out.push(REPLACEMENT_CHAR);
  }
  return out;
}

function isXmlSingleByteEncoding(enc: string): boolean {
  return (
    enc.startsWith('iso-8859-') ||
    enc.startsWith('windows-125') ||
    enc.startsWith('iso8859-') ||
    XML_SINGLE_BYTE_ENCODINGS.has(enc)
  );
}

/** 判断前 4 个字节是否是 UCS-4（含 BOM）或 EBCDIC 的 `<?xm` 开头。 */
function isXmlUcs4Start(d: Uint8Array): boolean {
  if (d.length < 4) return false;
  const h = (d[0] << 24) | (d[1] << 16) | (d[2] << 8) | d[3];
  switch (h >>> 0) {
    case 0x0000003c:
    case 0x3c000000:
    case 0x00003c00:
    case 0x003c0000:
    case 0x0000feff:
    case 0xfffe0000:
    case 0x4c6fa794:
      return true;
  }
  return false;
}

/** 对应 Go utf8.DecodeRune：非法序列返回 [-1, 1]（逐字节），否则返回 [码点, 字节数]。 */
function decodeUtf8Rune(b: Uint8Array, i: number): [number, number] {
  const b0 = b[i];
  if (b0 < 0x80) return [b0, 1];
  const rem = b.length - i;
  const cont = (k: number, lo = 0x80, hi = 0xbf): boolean => b[i + k] >= lo && b[i + k] <= hi;
  if (b0 >= 0xc2 && b0 <= 0xdf) {
    if (rem >= 2 && cont(1)) return [((b0 & 0x1f) << 6) | (b[i + 1] & 0x3f), 2];
  } else if (b0 >= 0xe0 && b0 <= 0xef) {
    const lo = b0 === 0xe0 ? 0xa0 : 0x80;
    const hi = b0 === 0xed ? 0x9f : 0xbf;
    if (rem >= 3 && cont(1, lo, hi) && cont(2)) {
      return [((b0 & 0x0f) << 12) | ((b[i + 1] & 0x3f) << 6) | (b[i + 2] & 0x3f), 3];
    }
  } else if (b0 >= 0xf0 && b0 <= 0xf4) {
    const lo = b0 === 0xf0 ? 0x90 : 0x80;
    const hi = b0 === 0xf4 ? 0x8f : 0xbf;
    if (rem >= 4 && cont(1, lo, hi) && cont(2) && cont(3)) {
      return [
        ((b0 & 0x07) << 18) | ((b[i + 1] & 0x3f) << 12) | ((b[i + 2] & 0x3f) << 6) | (b[i + 3] & 0x3f),
        4,
      ];
    }
  }
  return [-1, 1];
}

function extractRootOnce(data: Uint8Array): XmlName {
  let kind: XmlEncodingKind = 'utf8';
  let body = data;
  if (isXmlUcs4Start(data)) {
    // UCS-4 / EBCDIC 起始字节：不支持
    throw fatal();
  } else if (data.length >= 3 && data[0] === 0xef && data[1] === 0xbb && data[2] === 0xbf) {
    body = data.subarray(3);
  } else if (data.length >= 2 && data[0] === 0xfe && data[1] === 0xff) {
    kind = 'utf16be';
    body = data.subarray(2);
  } else if (data.length >= 2 && data[0] === 0xff && data[1] === 0xfe) {
    kind = 'utf16le';
    body = data.subarray(2);
  } else if (data.length >= 4 && data[0] === 0x00 && data[1] === 0x3c && data[2] === 0x00 && data[3] === 0x3f) {
    kind = 'utf16be';
  } else if (data.length >= 4 && data[0] === 0x3c && data[1] === 0x00 && data[2] === 0x3f && data[3] === 0x00) {
    kind = 'utf16le';
  }

  let declEnc = '';
  if (kind === 'utf8') {
    const head = body.length > 300 ? body.subarray(0, 300) : body;
    const m = XML_DECL_ENCODING_PEEK.exec(Buffer.from(head.buffer, head.byteOffset, head.length).toString('latin1'));
    if (m !== null) {
      declEnc = m[1].toLowerCase();
      if (isXmlSingleByteEncoding(declEnc)) kind = 'latin1';
    }
  }

  const s = new XmlScanner();
  if (kind === 'utf16le' || kind === 'utf16be') {
    if (body.length % 2 === 1) {
      // UTF16Reader 读到奇数个字节会抛 CharConversionException（Tika 随后把数据截半重试）
      throw malformedChar();
    }
    const u: number[] = [];
    for (let i = 0; i + 1 < body.length; i += 2) {
      u.push(kind === 'utf16le' ? body[i] | (body[i + 1] << 8) : (body[i] << 8) | body[i + 1]);
    }
    for (let i = 0; i < u.length; i++) {
      const c = u[i];
      if (c >= 0xd800 && c < 0xdc00 && i + 1 < u.length && u[i + 1] >= 0xdc00 && u[i + 1] < 0xe000) {
        s.r.push((c - 0xd800) * 0x400 + (u[i + 1] - 0xdc00) + 0x10000);
        i++;
      } else if (c >= 0xd800 && c < 0xe000) {
        // 孤立的代理项：UTF16Reader 抛 CharConversionException，与 UTF-8 的惰性规则一致
        if (s.r.length < 5) throw malformedChar();
        s.badTail = true;
        break;
      } else {
        s.r.push(c);
      }
    }
  } else if (kind === 'latin1') {
    if (XML_MULTI_BYTE_ENCODINGS.has(declEnc)) {
      s.r = decodeXmlMultiByte(body, declEnc);
    } else {
      s.r = Array.from(body);
    }
  } else {
    const lenient = declEnc !== '' && declEnc !== 'utf-8';
    for (let i = 0; i < body.length; ) {
      const [r, size] = decodeUtf8Rune(body, i);
      if (r < 0) {
        if (lenient) {
          // 声明的编码不是严格的 "UTF-8"（例如 utf8）时 Xerces 用 InputStreamReader，非法字节变成 U+FFFD
          s.r.push(REPLACEMENT_CHAR);
          i++;
          continue;
        }
        // 解码是惰性的：非法字节之前的内容照常解析，只有解析推进到这里才抛 CharConversionException；
        // 但前 4 个字符是编码探测时一次读完的，非法字节落在其中（含紧跟其后的第 5 个字符位置）会立即失败
        if (s.r.length < 5) throw malformedChar();
        s.badTail = true;
        break;
      }
      s.r.push(r);
      i += size;
    }
  }
  s.kind = kind;
  return s.parse();
}

function isXmlSpace(r: number): boolean {
  return r === 0x20 || r === 0x09 || r === 0x0d || r === 0x0a;
}

function isXmlChar(r: number): boolean {
  return (
    r === 0x9 || r === 0xa || r === 0xd || (r >= 0x20 && r <= 0xd7ff) || (r >= 0xe000 && r <= 0xfffd) ||
    (r >= 0x10000 && r <= 0x10ffff)
  );
}

/** 返回 XMLChar.CHARS 里 BMP 字符的标志位（xml-char-table.ts，由 JDK 的 XMLChar 机械转换）。 */
function xmlCharFlags(r: number): number {
  if (r < 0 || r > 0xffff) return 0;
  // 二分找到最后一个 start <= r 的游程
  let lo = 0;
  let hi = XML_CHAR_RUNS.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (XML_CHAR_RUNS[mid][0] <= r) lo = mid;
    else hi = mid - 1;
  }
  return XML_CHAR_RUNS[lo][1];
}

/** 码点数组的一段转字符串（分块，避免展开过长数组）。 */
function runesToString(r: readonly number[], start: number, end: number): string {
  let out = '';
  for (let i = start; i < end; i += 4096) out += String.fromCodePoint(...r.slice(i, Math.min(i + 4096, end)));
  return out;
}

/** Go strings.TrimSpace 使用的空白集合。 */
const GO_SPACE = /^[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g;

function goTrimSpace(s: string): string {
  return s.replace(GO_SPACE, '');
}

function validXmlEncodingName(enc: string): boolean {
  for (let i = 0; i < enc.length; i++) {
    const c = enc.charCodeAt(i);
    const letter = (c >= 0x41 && c <= 0x5a) || (c >= 0x61 && c <= 0x7a);
    if (i === 0 && !letter) return false;
    if (!letter && !(c >= 0x30 && c <= 0x39) && c !== 0x2e && c !== 0x5f && c !== 0x2d) return false;
  }
  return true;
}

interface XmlAttr {
  prefix: string;
  local: string;
  value: string;
}

const XML_NS = 'http://www.w3.org/XML/1998/namespace';
const XMLNS_NS = 'http://www.w3.org/2000/xmlns/';

/** 在解码后的字符序列上解析序言与根元素的起始标签。 */
class XmlScanner {
  r: number[] = [];
  pos = 0;
  kind: XmlEncodingKind = 'utf8';
  /** 序列之后还有非法字节：读到末尾说明解析器会撞上字符转换错误。 */
  badTail = false;
  hasDoctype = false;
  /** 为真时（DOCTYPE 带 SYSTEM 或 PUBLIC），解析器不会因未声明的实体报致命错误。 */
  externalDtd = false;
  /**
   * 记录内部子集声明的通用实体：true 表示可以出现在属性值里（内部实体且不含 `<`），
   * false 表示外部或含 `<`，引用它是致命错误。
   */
  entities = new Map<string, boolean>();
  /** 记录声明过的参数实体的替换文本。 */
  peValues = new Map<string, string>();
  /** 为真时按 XML 1.1 处理：允许 `xmlns:p=""`，不接受以冒号开头的元素名。 */
  version11 = false;
  /** 为真（`standalone="yes"`）时，即使有外部子集，未声明的实体引用也是致命错误。 */
  standalone = false;

  private fail(): XmlRootError {
    return this.pos >= this.r.length && this.badTail ? malformedChar() : fatal();
  }

  private at(offset: number): number {
    return this.pos + offset < this.r.length ? this.r[this.pos + offset] : -1;
  }

  private hasPrefix(p: string): boolean {
    for (let i = 0; i < p.length; i++) {
      if (this.at(i) !== p.charCodeAt(i)) return false;
    }
    return true;
  }

  /**
   * 判断名字的起始字符。XML 1.0 下 Xerces 用 XMLChar 的字符表（第 2 版的字母定义，Unicode 2.0 时代），
   * 补充平面的字符不算；XML 1.1 下用第 5 版的区间表。
   */
  private isNameStart(r: number): boolean {
    if (!this.version11) return (xmlCharFlags(r) & XML_MASK_NAME_START) !== 0;
    return (
      r === 0x3a || r === 0x5f || (r >= 0x41 && r <= 0x5a) || (r >= 0x61 && r <= 0x7a) || (r >= 0xc0 && r <= 0xd6) ||
      (r >= 0xd8 && r <= 0xf6) || (r >= 0xf8 && r <= 0x2ff) || (r >= 0x370 && r <= 0x37d) ||
      (r >= 0x37f && r <= 0x1fff) || (r >= 0x200c && r <= 0x200d) || (r >= 0x2070 && r <= 0x218f) ||
      (r >= 0x2c00 && r <= 0x2fef) || (r >= 0x3001 && r <= 0xd7ff) || (r >= 0xf900 && r <= 0xfdcf) ||
      (r >= 0xfdf0 && r <= 0xfffd) || (r >= 0x10000 && r <= 0xeffff)
    );
  }

  private isNameChar(r: number): boolean {
    if (!this.version11) return (xmlCharFlags(r) & XML_MASK_NAME) !== 0;
    return (
      this.isNameStart(r) || r === 0x2d || r === 0x2e || (r >= 0x30 && r <= 0x39) || r === 0xb7 ||
      (r >= 0x300 && r <= 0x36f) || (r >= 0x203f && r <= 0x2040)
    );
  }

  private skipSpace(): number {
    let n = 0;
    while (this.pos < this.r.length && isXmlSpace(this.r[this.pos])) {
      this.pos++;
      n++;
    }
    return n;
  }

  private parseName(): string {
    const start = this.pos;
    if (this.pos >= this.r.length || !this.isNameStart(this.r[this.pos])) return '';
    while (this.pos < this.r.length && this.isNameChar(this.r[this.pos])) this.pos++;
    return runesToString(this.r, start, this.pos);
  }

  /** 读取带引号的字面量，返回内容；内容里不能有同种引号。 */
  private quoted(): string | null {
    const q = this.at(0);
    if (q !== 0x22 && q !== 0x27) return null;
    this.pos++;
    const start = this.pos;
    while (this.pos < this.r.length) {
      const c = this.r[this.pos];
      if (c === q) {
        const v = runesToString(this.r, start, this.pos);
        this.pos++;
        return v;
      }
      if (!isXmlChar(c)) return null;
      this.pos++;
    }
    return null;
  }

  /** 读取 PUBLIC 标识符的第一个字面量：只允许 PubidChar（XMLChar 的 MASK_PUBID）。 */
  private quotedPubid(): boolean {
    const q = this.at(0);
    if (q !== 0x22 && q !== 0x27) return false;
    this.pos++;
    while (this.pos < this.r.length) {
      const c = this.r[this.pos];
      if (c === q) {
        this.pos++;
        return true;
      }
      if ((xmlCharFlags(c) & XML_MASK_PUB_ID) === 0) return false;
      this.pos++;
    }
    return false;
  }

  private expect(c: string): boolean {
    if (this.at(0) === c.charCodeAt(0)) {
      this.pos++;
      return true;
    }
    return false;
  }

  parse(): XmlName {
    try {
      return this.parseDocument();
    } catch (error) {
      if (error instanceof XmlRootError && this.badTail && this.pos >= this.r.length) {
        // 解析在非法字节处被迫停下：Tika 把数据截半后重试
        throw malformedChar();
      }
      throw error;
    }
  }

  private parseDocument(): XmlName {
    if (this.hasPrefix('<?xml') && isXmlSpace(this.at(5))) this.parseXmlDecl();
    for (;;) {
      this.skipSpace();
      if (this.pos >= this.r.length) throw this.fail();
      if (this.hasPrefix('<?')) this.parsePi();
      else if (this.hasPrefix('<!--')) this.parseComment();
      else if (this.hasPrefix('<!DOCTYPE') && !this.hasDoctype) this.parseDoctype();
      else if (this.at(0) === 0x3c && this.isNameStart(this.at(1))) return this.parseStartTag();
      else throw this.fail();
    }
  }

  private parseXmlDecl(): void {
    this.pos += 5;
    this.skipSpace();
    if (!this.hasPrefix('version')) throw fatal();
    this.pos += 7;
    this.skipSpace();
    if (!this.expect('=')) throw fatal();
    this.skipSpace();
    const version = this.quoted();
    if (version === null || (version !== '1.0' && version !== '1.1')) throw fatal();
    this.version11 = version === '1.1';
    let sawSpace = this.skipSpace() > 0;
    if (sawSpace && this.hasPrefix('encoding')) {
      this.pos += 8;
      this.skipSpace();
      if (!this.expect('=')) throw fatal();
      this.skipSpace();
      const enc = this.quoted();
      if (enc === null || enc === '' || !validXmlEncodingName(enc)) throw fatal();
      this.checkEncoding(enc.toLowerCase());
      sawSpace = this.skipSpace() > 0;
    }
    if (sawSpace && this.hasPrefix('standalone')) {
      this.pos += 10;
      this.skipSpace();
      if (!this.expect('=')) throw fatal();
      this.skipSpace();
      const v = this.quoted();
      if (v === null || (v !== 'yes' && v !== 'no')) throw fatal();
      this.standalone = v === 'yes';
      this.skipSpace();
    }
    if (!this.hasPrefix('?>')) throw fatal();
    this.pos += 2;
  }

  /** 校验 encoding 声明与实际探测到的字节序是否相容。 */
  private checkEncoding(enc: string): void {
    if (this.kind === 'utf16le' || this.kind === 'utf16be') {
      if (enc === 'utf-16' || enc === 'utf-16le' || enc === 'utf-16be' || enc === 'iso-10646-ucs-2' || enc === 'ucs-2') {
        return;
      }
      throw fatal();
    }
    if (this.kind === 'latin1') return;
    if (enc === 'utf-8' || enc === 'utf8') return;
    throw fatal();
  }

  private parsePi(): void {
    this.pos += 2;
    const target = this.parseName();
    if (target === '' || target.toLowerCase() === 'xml') throw fatal();
    if (this.hasPrefix('?>')) {
      this.pos += 2;
      return;
    }
    if (this.skipSpace() === 0) throw fatal();
    while (this.pos < this.r.length) {
      if (this.hasPrefix('?>')) {
        this.pos += 2;
        return;
      }
      if (!isXmlChar(this.r[this.pos])) throw fatal();
      this.pos++;
    }
    throw this.fail();
  }

  private parseComment(): void {
    this.pos += 4;
    while (this.pos < this.r.length) {
      const c = this.r[this.pos];
      if (c === 0x2d && this.at(1) === 0x2d) {
        if (this.at(2) === 0x3e) {
          this.pos += 3;
          return;
        }
        throw fatal();
      }
      if (!isXmlChar(c)) throw fatal();
      this.pos++;
    }
    throw this.fail();
  }

  private parseDoctype(): void {
    this.pos += 9;
    if (this.skipSpace() === 0 || this.parseName() === '') throw fatal();
    this.hasDoctype = true;
    this.skipSpace();
    if (this.hasPrefix('SYSTEM')) {
      this.externalDtd = true;
      this.pos += 6;
      if (this.skipSpace() === 0) throw fatal();
      if (this.quoted() === null) throw fatal();
    } else if (this.hasPrefix('PUBLIC')) {
      this.externalDtd = true;
      this.pos += 6;
      if (this.skipSpace() === 0) throw fatal();
      if (!this.quotedPubid()) throw fatal();
      if (this.skipSpace() === 0) throw fatal();
      if (this.quoted() === null) throw fatal();
    }
    this.skipSpace();
    if (this.at(0) === 0x5b) {
      this.pos++;
      this.skipInternalSubset();
      this.skipSpace();
    }
    if (!this.expect('>')) throw this.fail();
  }

  /**
   * 解析 DOCTYPE 的内部子集：只接受空白、参数实体引用、注释、处理指令和四种标记声明，
   * 其它内容（例如游离的引号）是致命错误；同时记录声明过的通用实体名，供属性值里的 `&name;` 校验。
   */
  private skipInternalSubset(): void {
    while (this.pos < this.r.length) {
      this.skipSpace();
      if (this.at(0) === 0x5d) {
        this.pos++;
        return;
      } else if (this.at(0) === 0x25) {
        this.pos++;
        const name = this.parseName();
        if (name === '' || !this.expect(';')) throw fatal();
        // 参数实体的替换文本必须本身是合法的标记声明（这里只认空串或以 `<` 开头），否则是致命错误
        const v = this.peValues.get(name);
        if (v === undefined || (goTrimSpace(v) !== '' && !goTrimSpace(v).startsWith('<'))) throw fatal();
      } else if (this.hasPrefix('<!--')) {
        this.parseComment();
      } else if (this.hasPrefix('<?')) {
        this.parsePi();
      } else if (this.hasPrefix('<!ENTITY')) {
        this.parseEntityDecl();
      } else if (this.hasPrefix('<!ELEMENT') || this.hasPrefix('<!ATTLIST') || this.hasPrefix('<!NOTATION')) {
        this.pos += 2;
        this.skipDeclaration();
      } else {
        throw this.fail();
      }
    }
    throw this.fail();
  }

  /** 解析 `<!ENTITY ...>`，记录实体名与是否可以出现在属性值里。 */
  private parseEntityDecl(): void {
    this.pos += 8;
    if (this.skipSpace() === 0) throw fatal();
    const parameter = this.expect('%');
    if (parameter && this.skipSpace() === 0) throw fatal();
    const name = this.parseName();
    if (name === '' || this.skipSpace() === 0) throw fatal();
    let value = '';
    let external = true;
    const c = this.at(0);
    if (c === 0x22 || c === 0x27) {
      const v = this.quoted();
      if (v === null) throw fatal();
      value = v;
      external = false;
    }
    if (parameter) {
      this.peValues.set(name, value);
    } else if (!this.entities.has(name)) {
      this.entities.set(name, !external && !value.includes('<'));
    }
    this.skipDeclaration();
  }

  /** 跳到标记声明结尾的 `>`，引号里的 `>` 不算。 */
  private skipDeclaration(): void {
    while (this.pos < this.r.length) {
      const c = this.r[this.pos];
      if (c === 0x3e) {
        this.pos++;
        return;
      } else if (c === 0x22 || c === 0x27) {
        this.pos++;
        while (this.pos < this.r.length && this.r[this.pos] !== c) this.pos++;
        if (this.pos >= this.r.length) throw this.fail();
        this.pos++;
      } else {
        if (!isXmlChar(c)) throw fatal();
        this.pos++;
      }
    }
    throw this.fail();
  }

  private parseStartTag(): XmlName {
    this.pos++; // <
    const qname = this.parseName();
    const attrs: XmlAttr[] = [];
    const seen = new Set<string>();
    for (;;) {
      const hadSpace = this.skipSpace() > 0;
      if (this.pos >= this.r.length) throw this.fail();
      if (this.at(0) === 0x3e) {
        this.pos++;
        break;
      }
      if (this.at(0) === 0x2f && this.at(1) === 0x3e) {
        this.pos += 2;
        break;
      }
      if (!hadSpace) throw fatal();
      const an = this.parseName();
      if (an === '') throw fatal();
      this.skipSpace();
      if (!this.expect('=')) throw this.fail();
      this.skipSpace();
      const value = this.attrValue();
      if (seen.has(an)) throw fatal();
      seen.add(an);
      const [prefix, local] = this.splitQName(an);
      attrs.push({ prefix, local, value });
    }

    const bindings = new Map<string, string>([['xml', XML_NS]]);
    let defaultNs = '';
    for (const a of attrs) {
      if (a.prefix === '' && a.local === 'xmlns') {
        if (a.value === XML_NS || a.value === XMLNS_NS) throw fatal();
        defaultNs = a.value;
      } else if (a.prefix === 'xmlns') {
        if (
          a.local === 'xmlns' || (a.value === '' && !this.version11) || a.value === XMLNS_NS ||
          (a.local === 'xml') !== (a.value === XML_NS)
        ) {
          throw fatal();
        }
        if (a.value === '') {
          // XML 1.1：取消前缀绑定
          bindings.delete(a.local);
        } else {
          bindings.set(a.local, a.value);
        }
      }
    }
    // 带前缀的属性必须绑定；展开后同名的属性视为重复
    const expanded = new Set<string>();
    for (const a of attrs) {
      if (a.prefix === '') {
        if (a.local === 'xmlns') continue;
        const key = `\u0001${a.local}`;
        if (expanded.has(key)) throw fatal();
        expanded.add(key);
        continue;
      }
      if (a.prefix === 'xmlns') continue;
      const uri = bindings.get(a.prefix);
      if (uri === undefined) throw fatal();
      const key = `${uri}\u0001${a.local}`;
      if (expanded.has(key)) throw fatal();
      expanded.add(key);
    }
    const [prefix, local] = this.splitQName(qname);
    if (prefix === '') return { ns: defaultNs, local };
    const uri = bindings.get(prefix);
    if (uri === undefined) throw fatal();
    return { ns: uri, local };
  }

  /** 把 `prefix:local` 拆开；多个冒号、空前缀或空本地名都是命名空间错误。 */
  private splitQName(q: string): [prefix: string, local: string] {
    const i = q.indexOf(':');
    if (i < 0) return ['', q];
    if (i === 0) {
      // XML 1.0：Xerces 把以冒号开头的名字整体当作无前缀的本地名；XML 1.1 则报错
      if (this.version11) throw fatal();
      return ['', q];
    }
    const prefix = q.slice(0, i);
    const local = q.slice(i + 1);
    if (prefix === '' || local === '' || local.includes(':')) throw fatal();
    return [prefix, local];
  }

  /** 读取属性值：不允许 `<`，实体引用认预定义的五个、字符引用和内部子集声明过的实体；DOCTYPE 带外部子集时放过未声明的实体。 */
  private attrValue(): string {
    const q = this.at(0);
    if (q !== 0x22 && q !== 0x27) throw this.fail();
    this.pos++;
    let out = '';
    while (this.pos < this.r.length) {
      const c = this.r[this.pos];
      if (c === q) {
        this.pos++;
        return out;
      } else if (c === 0x3c) {
        throw fatal();
      } else if (c === 0x26) {
        out += this.reference();
      } else {
        if (!isXmlChar(c)) throw fatal();
        out += String.fromCodePoint(c);
        this.pos++;
      }
    }
    throw this.fail();
  }

  private reference(): string {
    this.pos++; // &
    if (this.at(0) === 0x23) {
      this.pos++;
      let base = 10;
      if (this.at(0) === 0x78) {
        base = 16;
        this.pos++;
      }
      let v = 0;
      let digits = 0;
      while (this.pos < this.r.length) {
        const c = this.r[this.pos];
        let d = -1;
        if (c >= 0x30 && c <= 0x39) d = c - 0x30;
        else if (base === 16 && c >= 0x61 && c <= 0x66) d = c - 0x61 + 10;
        else if (base === 16 && c >= 0x41 && c <= 0x46) d = c - 0x41 + 10;
        if (d < 0) break;
        v = v * base + d;
        digits++;
        this.pos++;
        if (v > 0x10ffff) throw fatal();
      }
      if (digits === 0 || !this.expect(';') || !isXmlChar(v)) throw fatal();
      return String.fromCodePoint(v);
    }
    const name = this.parseName();
    if (name === '' || !this.expect(';')) throw fatal();
    switch (name) {
      case 'lt':
        return '<';
      case 'gt':
        return '>';
      case 'amp':
        return '&';
      case 'quot':
        return '"';
      case 'apos':
        return "'";
    }
    const ok = this.entities.get(name);
    if (ok !== undefined) {
      if (!ok) throw fatal();
      return '';
    }
    if (this.externalDtd && !this.standalone) return '';
    throw fatal();
  }
}
