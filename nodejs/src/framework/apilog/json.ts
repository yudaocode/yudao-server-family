/**
 * API 日志里用到的 Jackson 行为（固定 Java 的 Spring ObjectMapper 没有改动解析与输出特性），对应
 * ApiAccessLogFilter#sanitizeJson：解析成树、删除敏感字段再紧凑输出。规则与 Go 的 apilog/json.go 相同：
 *   - 只读根值，之后的内容不再解析（FAIL_ON_TRAILING_TOKENS 关闭），但根值是数字或 true/false/null 时后面须是空白；
 *   - 空白只认空格、\t、\n、\r；不认注释、单引号、未加引号的键、尾逗号、前导零、+1、.5、1.、NaN；
 *   - 重复的键保留第一次出现的位置、取最后的值（ObjectNode 用 LinkedHashMap）；
 *   - 整数原样输出（-0 输出 0）；浮点按 double 解析后用 Java Double.toString 的格式输出，溢出为 "Infinity" 字符串；
 *   - 字符串只转义 "、\ 与小于 0x20 的控制字符（\b \t \n \f \r，其余 \u00XX 大写十六进制），其它字符原样；
 *     落单的代理项按 MySQL Connector/J 写入时的结果（Java String#getBytes 的替换字符）记为 ?。
 */

const MAX_DEPTH = 1000;
const MAX_NUMBER_LENGTH = 1000;
const MAX_NAME_LENGTH = 50_000;
const MAX_STRING_LENGTH = 20_000_000;

type JsonNode =
  | { kind: 'object'; keys: string[]; items: JsonNode[] }
  | { kind: 'array'; items: JsonNode[] }
  | { kind: 'string'; text: string }
  /** 直接输出的文本：数字、true、false、null、"Infinity"。 */
  | { kind: 'raw'; text: string; scalar: boolean };

class JsonSyntaxError extends Error {}

function fail(): never {
  throw new JsonSyntaxError('JSON 格式不正确');
}

/** 落单的代理项换成 ?（Java String#getBytes(UTF-8) 的替换字符；JavaScript 的 UTF-8 编码会换成 U+FFFD）。 */
export function replaceLoneSurrogates(text: string): string {
  return text.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '?');
}

const HEX = '0123456789ABCDEF';

/** Jackson WriterBasedJsonGenerator 的字符串字面量（含引号）。 */
export function quoteJson(text: string): string {
  let out = '"';
  for (const char of replaceLoneSurrogates(text)) {
    const code = char.charCodeAt(0);
    if (char === '"' || char === '\\') {
      out += `\\${char}`;
    } else if (code >= 0x20) {
      out += char;
    } else if (char === '\b') {
      out += '\\b';
    } else if (char === '\t') {
      out += '\\t';
    } else if (char === '\n') {
      out += '\\n';
    } else if (char === '\f') {
      out += '\\f';
    } else if (char === '\r') {
      out += '\\r';
    } else {
      out += `\\u00${HEX[code >> 4]}${HEX[code & 0xf]}`;
    }
  }
  return `${out}"`;
}

/**
 * Java Double#toString：10^-3 <= |d| < 10^7 用定点小数（至少一位小数），否则用 `d.dddE±n`；数字取能还原该 double 的
 * 最短十进制，只有一位时取能还原的两位。JDK 17 个别值不是最短（如 1e23），这类值与 Java 不同（与 Go 相同）。
 */
export function javaDoubleString(value: number): string {
  if (Number.isNaN(value)) {
    return 'NaN';
  }
  if (value === Infinity) {
    return 'Infinity';
  }
  if (value === -Infinity) {
    return '-Infinity';
  }
  if (value === 0) {
    return Object.is(value, -0) ? '-0.0' : '0.0';
  }
  const sign = value < 0 ? '-' : '';
  const abs = Math.abs(value);
  let formatted = abs.toExponential();
  if (!formatted.includes('.')) {
    const two = abs.toExponential(1);
    if (Number(two) === abs) {
      formatted = two;
    }
  }
  const [rawMantissa = '', exponentText = '0'] = formatted.split('e');
  let mantissa = rawMantissa.includes('.') ? rawMantissa.replace(/0+$/, '').replace(/\.$/, '') : rawMantissa;
  if (mantissa === '') {
    mantissa = '0';
  }
  const digits = mantissa.replace('.', '');
  const exponent = Number(exponentText);
  if (abs >= 1e-3 && abs < 1e7) {
    const point = exponent + 1;
    let intPart: string;
    let fracPart: string;
    if (point <= 0) {
      intPart = '0';
      fracPart = '0'.repeat(-point) + digits;
    } else if (point >= digits.length) {
      intPart = digits + '0'.repeat(point - digits.length);
      fracPart = '0';
    } else {
      intPart = digits.slice(0, point);
      fracPart = digits.slice(point);
    }
    return `${sign}${intPart}.${fracPart}`;
  }
  const frac = digits.slice(1) === '' ? '0' : digits.slice(1);
  return `${sign}${digits.slice(0, 1)}.${frac}E${exponent}`;
}

function isJacksonSpace(code: number): boolean {
  return code === 0x20 || code === 0x09 || code === 0x0a || code === 0x0d;
}

const IDENTIFIER_PART = /^[$_\p{L}\p{Nd}\p{Nl}\p{Mn}\p{Mc}\p{Pc}\p{Sc}\p{Cf}]$/u;

/** Java Character#isJavaIdentifierPart。 */
function isJavaIdentifierPart(codePoint: number): boolean {
  if (codePoint <= 0x08 || (codePoint >= 0x0e && codePoint <= 0x1b) || (codePoint >= 0x7f && codePoint <= 0x9f)) {
    return true; // isIdentifierIgnorable
  }
  return IDENTIFIER_PART.test(String.fromCodePoint(codePoint));
}

class Parser {
  private pos = 0;
  private depth = 0;

  constructor(private readonly src: string) {}

  parseRoot(): JsonNode {
    if (!this.skipSpace()) {
      fail(); // No content to map due to end-of-input
    }
    const node = this.parseValue();
    // ReaderBasedJsonParser#_verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
    if (node.kind === 'raw' && node.scalar && this.pos < this.src.length && !isJacksonSpace(this.src.charCodeAt(this.pos))) {
      fail();
    }
    return node;
  }

  private skipSpace(): boolean {
    while (this.pos < this.src.length && isJacksonSpace(this.src.charCodeAt(this.pos))) {
      this.pos++;
    }
    return this.pos < this.src.length;
  }

  private peek(): string {
    return this.src[this.pos] ?? '';
  }

  private parseValue(): JsonNode {
    const char = this.peek();
    switch (char) {
      case '{':
        return this.parseObject();
      case '[':
        return this.parseArray();
      case '"':
        return { kind: 'string', text: this.parseString(MAX_STRING_LENGTH) };
      case 't':
        return this.parseLiteral('true');
      case 'f':
        return this.parseLiteral('false');
      case 'n':
        return this.parseLiteral('null');
      default:
        if (char === '-' || (char >= '0' && char <= '9')) {
          return this.parseNumber();
        }
        return fail();
    }
  }

  private enter(): void {
    this.depth++;
    if (this.depth > MAX_DEPTH) {
      fail();
    }
  }

  private parseObject(): JsonNode {
    this.enter();
    this.pos++; // {
    const node: JsonNode = { kind: 'object', keys: [], items: [] };
    if (!this.skipSpace()) {
      fail();
    }
    if (this.peek() === '}') {
      this.pos++;
      this.depth--;
      return node;
    }
    const index = new Map<string, number>();
    for (;;) {
      if (!this.skipSpace() || this.peek() !== '"') {
        fail();
      }
      const key = this.parseString(MAX_NAME_LENGTH);
      if (!this.skipSpace() || this.peek() !== ':') {
        fail();
      }
      this.pos++;
      if (!this.skipSpace()) {
        fail();
      }
      const value = this.parseValue();
      const existing = index.get(key);
      if (existing !== undefined) {
        node.items[existing] = value; // LinkedHashMap#put：位置不变，值替换
      } else {
        index.set(key, node.keys.length);
        node.keys.push(key);
        node.items.push(value);
      }
      if (!this.skipSpace()) {
        fail();
      }
      const next = this.peek();
      this.pos++;
      if (next === '}') {
        this.depth--;
        return node;
      }
      if (next !== ',') {
        fail();
      }
    }
  }

  private parseArray(): JsonNode {
    this.enter();
    this.pos++; // [
    const node: JsonNode = { kind: 'array', items: [] };
    if (!this.skipSpace()) {
      fail();
    }
    if (this.peek() === ']') {
      this.pos++;
      this.depth--;
      return node;
    }
    for (;;) {
      if (!this.skipSpace()) {
        fail();
      }
      node.items.push(this.parseValue());
      if (!this.skipSpace()) {
        fail();
      }
      const next = this.peek();
      this.pos++;
      if (next === ']') {
        this.depth--;
        return node;
      }
      if (next !== ',') {
        fail();
      }
    }
  }

  /** true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。 */
  private parseLiteral(word: string): JsonNode {
    const end = this.pos + word.length;
    if (this.src.slice(this.pos, end) !== word) {
      fail();
    }
    if (end < this.src.length && isJavaIdentifierPart(this.src.codePointAt(end) ?? 0)) {
      fail();
    }
    this.pos = end;
    return { kind: 'raw', text: word, scalar: true };
  }

  private parseString(limit: number): string {
    this.pos++; // "
    const parts: string[] = [];
    let length = 0;
    let start = this.pos;
    for (;;) {
      if (this.pos >= this.src.length) {
        fail();
      }
      const code = this.src.charCodeAt(this.pos);
      if (code === 0x22) {
        parts.push(this.src.slice(start, this.pos));
        length += this.pos - start;
        this.pos++;
        if (length > limit) {
          fail();
        }
        return parts.join('');
      }
      if (code < 0x20) {
        fail(); // 未转义的控制字符
      }
      if (code !== 0x5c) {
        this.pos++;
        continue;
      }
      parts.push(this.src.slice(start, this.pos));
      length += this.pos - start;
      this.pos++;
      const escape = this.src[this.pos] ?? '';
      this.pos++;
      let unit: string;
      switch (escape) {
        case '"':
        case '\\':
        case '/':
          unit = escape;
          break;
        case 'b':
          unit = '\b';
          break;
        case 'f':
          unit = '\f';
          break;
        case 'n':
          unit = '\n';
          break;
        case 'r':
          unit = '\r';
          break;
        case 't':
          unit = '\t';
          break;
        case 'u': {
          const hex = this.src.slice(this.pos, this.pos + 4);
          if (!/^[0-9A-Fa-f]{4}$/.test(hex)) {
            fail();
          }
          this.pos += 4;
          unit = String.fromCharCode(parseInt(hex, 16));
          break;
        }
        default:
          return fail();
      }
      parts.push(unit);
      length += 1;
      start = this.pos;
    }
  }

  private digits(): number {
    const start = this.pos;
    while (this.pos < this.src.length && this.src.charCodeAt(this.pos) >= 0x30 && this.src.charCodeAt(this.pos) <= 0x39) {
      this.pos++;
    }
    return this.pos - start;
  }

  private parseNumber(): JsonNode {
    const start = this.pos;
    if (this.peek() === '-') {
      this.pos++;
    }
    const intStart = this.pos;
    const intLength = this.digits();
    if (intLength === 0 || (intLength > 1 && this.src[intStart] === '0')) {
      fail();
    }
    let floating = false;
    let fracLength = 0;
    let expLength = 0;
    if (this.peek() === '.') {
      floating = true;
      this.pos++;
      fracLength = this.digits();
      if (fracLength === 0) {
        fail();
      }
    }
    if (this.peek() === 'e' || this.peek() === 'E') {
      floating = true;
      this.pos++;
      if (this.peek() === '+' || this.peek() === '-') {
        this.pos++;
      }
      expLength = this.digits();
      if (expLength === 0) {
        fail();
      }
    }
    if (intLength + fracLength + expLength > MAX_NUMBER_LENGTH) {
      fail();
    }
    const literal = this.src.slice(start, this.pos);
    if (!floating) {
      return { kind: 'raw', text: literal === '-0' ? '0' : literal, scalar: true };
    }
    const value = Number(literal);
    if (value === Infinity || value === -Infinity) {
      // Jackson 默认 QUOTE_NON_NUMERIC_NUMBERS：非有限的 double 输出成字符串
      return { kind: 'raw', text: value > 0 ? '"Infinity"' : '"-Infinity"', scalar: true };
    }
    return { kind: 'raw', text: javaDoubleString(value), scalar: true };
  }
}

function sanitizeNode(node: JsonNode, isSanitized: (key: string) => boolean): void {
  if (node.kind === 'array') {
    node.items.forEach((item) => sanitizeNode(item, isSanitized));
  } else if (node.kind === 'object') {
    const keys: string[] = [];
    const items: JsonNode[] = [];
    node.keys.forEach((key, i) => {
      const item = node.items[i];
      if (item === undefined || isSanitized(key)) {
        return;
      }
      sanitizeNode(item, isSanitized);
      keys.push(key);
      items.push(item);
    });
    node.keys = keys;
    node.items = items;
  }
}

function writeNode(node: JsonNode): string {
  switch (node.kind) {
    case 'object':
      return `{${node.keys.map((key, i) => `${quoteJson(key)}:${writeNode(node.items[i] as JsonNode)}`).join(',')}}`;
    case 'array':
      return `[${node.items.map((item) => writeNode(item)).join(',')}]`;
    case 'string':
      return quoteJson(node.text);
    default:
      return node.text;
  }
}

/**
 * ApiAccessLogFilter#sanitizeJson：请求体（按 UTF-8 读成字符串，非法字节为 U+FFFD）为空或解析失败返回 null，否则递归删除
 * isSanitized 为真的键后紧凑输出。
 */
export function sanitizeJson(body: Buffer | null, isSanitized: (key: string) => boolean): string | null {
  if (body === null || body.length === 0) {
    return null;
  }
  let root: JsonNode;
  try {
    root = new Parser(body.toString('utf8')).parseRoot();
  } catch (error) {
    if (error instanceof JsonSyntaxError || error instanceof RangeError) {
      return null;
    }
    throw error;
  }
  sanitizeNode(root, isSanitized);
  return writeNode(root);
}
