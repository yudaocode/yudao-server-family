import { compileJavaRegex, UnsupportedRegexError } from './regex-utils.js';
import type { MediaType } from './media-type.js';

/** 对应 MagicDetector 里正则类型固定读取的窗口大小（8KB）。 */
const REGEX_MAGIC_LENGTH = 8 * 1024;

const UTF8_LENIENT = new TextDecoder('utf-8', { ignoreBOM: true });

/** 对应 Go strconv.ParseInt：严格的带符号整数解析（无前缀、无下划线），超出 bits 位范围报错。 */
export function parseGoInt(s: string, radix: number, bits: 32 | 64): bigint {
  const m = /^([+-]?)([0-9a-zA-Z]+)$/.exec(s);
  if (m === null) throw new Error(`filetype: 非法整数 ${JSON.stringify(s)}`);
  let v = 0n;
  const big = BigInt(radix);
  for (const ch of m[2]) {
    const d = parseInt(ch, 36);
    if (d >= radix) throw new Error(`filetype: 非法整数 ${JSON.stringify(s)}`);
    v = v * big + BigInt(d);
  }
  if (m[1] === '-') v = -v;
  const limit = 1n << BigInt(bits - 1);
  if (v < -limit || v >= limit) throw new Error(`filetype: 整数越界 ${JSON.stringify(s)}`);
  return v;
}

/** 对应 MagicDetector：在字节流的偏移区间里查找固定字节、带掩码的字节或正则。 */
export class MagicDetector {
  readonly length: number;
  readonly patternLength: number;
  readonly pattern: Uint8Array;
  readonly mask: Uint8Array;
  // regex 与 special 二选一：special 是不翻译成 JS 正则（反向引用、环视）的两条规则的手写等价实现。
  private regex: RegExp | null = null;
  private special: ((region: Uint8Array) => boolean) | null = null;

  /** 对应 MagicDetector 构造器：pattern 先按 mask 取位，长度取 pattern 与 mask 的较大者。 */
  constructor(
    readonly type: MediaType,
    pattern: Uint8Array,
    mask: Uint8Array | null,
    readonly isRegex: boolean,
    readonly ignoreCase: boolean,
    readonly offsetBegin: number,
    readonly offsetEnd: number,
  ) {
    if (offsetBegin < 0 || offsetEnd < offsetBegin) {
      throw new Error(`filetype: Invalid offset range: [${offsetBegin},${offsetEnd}]`);
    }
    const maskLen = mask === null ? 0 : mask.length;
    this.patternLength = Math.max(pattern.length, maskLen);
    this.length = isRegex ? REGEX_MAGIC_LENGTH : this.patternLength;
    this.mask = new Uint8Array(this.patternLength);
    this.pattern = new Uint8Array(this.patternLength);
    for (let i = 0; i < this.patternLength; i++) {
      this.mask[i] = mask !== null && i < mask.length ? mask[i] : 0xff;
      if (i < pattern.length) this.pattern[i] = pattern[i] & this.mask[i];
    }
    if (isRegex) this.compileRegex();
  }

  private compileRegex(): void {
    // Java 里是 new String(pattern, UTF_8)；非法字节按替换字符处理
    const text = UTF8_LENIENT.decode(this.pattern);
    try {
      this.regex = compileJavaRegex(this.ignoreCase ? `(?i)${text}` : text, false);
      return;
    } catch (error) {
      if (!(error instanceof UnsupportedRegexError)) throw error;
    }
    if (text.includes(String.raw`.{43}\1`)) {
      this.special = matchMsOwner;
    } else if (text.includes(String.raw`(?<=[\x00][^\x00]{0,10})`)) {
      this.special = matchDbf;
    } else {
      throw new Error(`filetype: 无法翻译的正则 ${JSON.stringify(text)}`);
    }
  }

  getLength(): number {
    return this.patternLength;
  }

  /**
   * 对应 MagicDetector.detect 返回非 octet-stream：data 是 magic 头部（最多 64KB）。
   * 与 Java 一样，缓冲区按「窗口 + 偏移区间」分配并以 0 补齐，正则会在补齐的 0 上继续匹配。
   */
  matches(data: Uint8Array): boolean {
    if (data.length < this.offsetBegin) return false;
    const buf = new Uint8Array(this.length + (this.offsetEnd - this.offsetBegin));
    const src = data.subarray(this.offsetBegin);
    const read = Math.min(src.length, buf.length);
    buf.set(src.subarray(0, read));
    if (this.isRegex) return this.matchRegex(buf);
    if (read < this.length) return false;
    for (let i = 0; i <= this.offsetEnd - this.offsetBegin; i++) {
      let match = true;
      for (let j = 0; match && j < this.length; j++) {
        let masked = buf[i + j] & this.mask[j];
        if (this.ignoreCase && masked >= 0x41 && masked <= 0x5a) masked += 0x20;
        match = masked === this.pattern[j];
      }
      if (match) return true;
    }
    return false;
  }

  /** 对应 Java 的 ISO_8859_1 解码加 region(i, length+i).lookingAt()：每个字节当作一个 Latin-1 字符。 */
  private matchRegex(buf: Uint8Array): boolean {
    const span = this.offsetEnd - this.offsetBegin;
    if (this.special !== null) {
      for (let i = 0; i <= span; i++) {
        if (this.special(buf.subarray(i, i + this.length))) return true;
      }
      return false;
    }
    const regex = this.regex as RegExp;
    const text = Buffer.from(buf.buffer, buf.byteOffset, buf.length).toString('latin1');
    for (let i = 0; i <= span; i++) {
      if (regex.test(text.slice(i, i + this.length))) return true;
    }
    return false;
  }
}

/**
 * application/x-ms-owner 的正则 `(?s)^([\x05-\x0F])[\x00\x20-\x7E]{10}.{43}\1\x00` 的手写等价（含反向引用）。
 */
function matchMsOwner(b: Uint8Array): boolean {
  if (b.length < 56 || b[0] < 0x05 || b[0] > 0x0f) return false;
  for (let k = 1; k <= 10; k++) {
    if (b[k] !== 0 && (b[k] < 0x20 || b[k] > 0x7e)) return false;
  }
  return b[54] === b[0] && b[55] === 0;
}

const DBF_FIRST_BYTES = new Set([0x02, 0x03, 0x30, 0x31, 0x32, 0x43, 0x63, 0x83, 0x8b, 0xcb, 0xf5, 0xe5, 0xfb]);

/**
 * application/x-dbf 的正则（含 `(?<=[\x00][^\x00]{0,10})` 环视）的手写等价：
 * 首字节取自固定集合，第 3、4 字节在给定范围，偏移 8-11 处的两组二选一，偏移 43 前的最近一个 0 与它之间
 * 不超过 10 个非 0 字节，偏移 43 处是 A-Z、@ 或 +。
 */
function matchDbf(b: Uint8Array): boolean {
  if (b.length < 44) return false;
  if (!DBF_FIRST_BYTES.has(b[0])) return false;
  if (b[2] < 0x01 || b[2] > 0x0c || b[3] < 0x01 || b[3] > 0x1f) return false;
  if (!(b[9] !== 0 || b[8] >= 0x41)) return false;
  if (!((b[10] !== 0 && b[10] !== 1) || b[11] !== 0)) return false;
  let run = 0;
  while (42 - run >= 0 && b[42 - run] !== 0) run++;
  if (run > 10 || 42 - run < 0) return false;
  const c = b[43];
  return (c >= 0x41 && c <= 0x5a) || c === 0x40 || c === 0x2b;
}

/** 对应 MagicDetector.parse：offset 形如 `0` 或 `0:8192`，value 与 mask 按 type 解码。 */
export function parseMagicDetector(
  type: MediaType,
  kind: string,
  offset: string | null,
  value: string | null,
  mask: string | null,
): MagicDetector {
  let start = 0;
  let end = 0;
  if (offset !== null) {
    const colon = offset.indexOf(':');
    if (colon === -1) {
      start = end = Number(parseGoInt(offset, 10, 32));
    } else {
      start = Number(parseGoInt(offset.slice(0, colon), 10, 32));
      end = Number(parseGoInt(offset.slice(colon + 1), 10, 32));
    }
  }
  const pattern = decodeMagicValue(value, kind);
  const maskBytes = mask === null ? null : decodeMagicValue(mask, kind);
  if (pattern === null) throw new Error('filetype: Magic match pattern is null');
  return new MagicDetector(type, pattern, maskBytes, kind === 'regex', kind === 'stringignorecase', start, end);
}

function bytesOf(...values: number[]): Uint8Array {
  return Uint8Array.from(values.map((v) => v & 0xff));
}

/**
 * 对应 MagicDetector.decodeValue：按类型把 XML 里的文本值解码成字节。
 * 值或类型缺失时返回 null（由构造器报错）。
 */
function decodeMagicValue(value: string | null, kind: string): Uint8Array | null {
  if (value === null) return null;
  let tmp = value;
  let radix = 8;
  if (value.startsWith('0x')) {
    tmp = value.slice(2);
    radix = 16;
  }
  switch (kind) {
    case 'string':
    case 'regex':
    case 'unicodeLE':
    case 'unicodeBE':
      return decodeMagicString(value, kind);
    case 'stringignorecase':
      return decodeMagicString(value.toLowerCase(), kind);
    case 'byte':
      return new Uint8Array(Buffer.from(tmp, 'utf8'));
    case 'host16':
    case 'little16': {
      const i = Number(BigInt.asIntN(32, parseGoInt(tmp, radix, 32)));
      return bytesOf(i, i >> 8);
    }
    case 'big16': {
      const i = Number(BigInt.asIntN(32, parseGoInt(tmp, radix, 32)));
      return bytesOf(i >> 8, i);
    }
    case 'host32':
    case 'little32': {
      const i = parseGoInt(tmp, radix, 64);
      return bytesOf(...[0n, 8n, 16n, 24n].map((s) => Number(BigInt.asUintN(8, i >> s))));
    }
    case 'big32': {
      const i = parseGoInt(tmp, radix, 64);
      return bytesOf(...[24n, 16n, 8n, 0n].map((s) => Number(BigInt.asUintN(8, i >> s))));
    }
  }
  return null;
}

const JAVA_DIGIT = /^\p{Nd}$/u;

function isJavaDigit(c: number): boolean {
  return JAVA_DIGIT.test(String.fromCharCode(c));
}

/**
 * 对应 MagicDetector.decodeString：支持 `0x` 十六进制串，以及 `\\`、`\xHH`、`\r`、`\n`
 * 和八进制转义；其它反斜杠序列按 Java 原实现处理（例如 `\t` 会得到一个 0 字节再接字母 t）。
 */
function decodeMagicString(value: string, kind: string): Uint8Array {
  if (value.startsWith('0x')) {
    const vals = new Uint8Array(Math.floor((value.length - 2) / 2));
    for (let i = 0; i < vals.length; i++) {
      vals[i] = Number(parseGoInt(value.slice(2 + i * 2, 4 + i * 2), 16, 32)) & 0xff;
    }
    return vals;
  }
  const n = value.length;
  const chars: number[] = [];
  for (let i = 0; i < n; i++) {
    const c = value.charCodeAt(i);
    if (c !== 0x5c) {
      chars.push(c);
      continue;
    }
    if (i + 1 >= n) throw new Error('filetype: magic 值以反斜杠结尾');
    const next = value[i + 1];
    if (next === '\\') {
      chars.push(0x5c);
      i++;
    } else if (next === 'x') {
      if (i + 4 > n) throw new Error('filetype: magic 值的 \\x 转义不完整');
      chars.push(Number(parseGoInt(value.slice(i + 2, i + 4), 16, 32)) & 0xffff);
      i += 3;
    } else if (next === 'r') {
      chars.push(0x0d);
      i++;
    } else if (next === 'n') {
      chars.push(0x0a);
      i++;
    } else {
      let j = i + 1;
      while (j < i + 4 && j < n && isJavaDigit(value.charCodeAt(j))) j++;
      // Short.decode("0" + digits)：八进制，取低 8 位；出现 8、9 时 Java 抛 NumberFormatException
      const v = Number(parseGoInt(`0${value.slice(i + 1, j)}`, 8, 32));
      chars.push((((v & 0xff) << 24) >> 24) & 0xffff);
      i = j - 1;
    }
  }
  if (kind === 'unicodeLE') return bytesOf(...chars.flatMap((c) => [c, c >> 8]));
  if (kind === 'unicodeBE') return bytesOf(...chars.flatMap((c) => [c >> 8, c]));
  return Uint8Array.from(chars.map((c) => c & 0xff));
}
