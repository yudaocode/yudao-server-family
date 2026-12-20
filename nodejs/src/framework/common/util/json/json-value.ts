/**
 * 按 Java 侧的类型模型处理任意 JSON 值：Jackson 2.21.4 把 JSON 读成 `Map<String, Object>`（UntypedObjectDeserializer）、
 * yudao 的 ObjectMapper 再写回 JSON，以及这些对象的 `Object#toString`。与 Go `framework/javajson` 同一套规则。
 *
 * - 读取：对象是 LinkedHashMap（重复的键保留第一次出现的位置、取最后的值，数组下标形式的键不重排），数组是 ArrayList；
 *   整数按大小为 Integer、Long 或 BigInteger（-0 为 0），带小数点或指数的为 Double（溢出为 ±Infinity）；数字保留输入原文。
 * - 写出：Long 不在 (-2^53+1, 2^53-1) 开区间内时写成字符串（yudao NumberSerializer），Integer、BigInteger 照写数字；
 *   Double 按 Java Double#toString，非有限值写成字符串（QUOTE_NON_NUMERIC_NUMBERS）；字符串按 Jackson 的转义。
 * - toString：String 原样，数字与布尔按 Java 文本，Map 为 `{k=v, k2=v2}`，List 为 `[a, b]`，嵌套的 null 为 `null`。
 *
 * 只读第一个根值，其后的文本忽略（yudao 的 ObjectMapper 没有开启 FAIL_ON_TRAILING_TOKENS）。
 */
import { javaDoubleString, quoteJson } from '../../../apilog/json.js';

export type JavaKind = 'null' | 'bool' | 'string' | 'int' | 'long' | 'bigint' | 'double' | 'object' | 'array';

/** Jackson 2.21.4 StreamReadConstraints 的默认上限，超出时按 JSON 处理异常（yudao 系统异常）。 */
export const MAX_DEPTH = 1000;
export const MAX_NUMBER_LENGTH = 1000;
export const MAX_NAME_BYTES = 50_000;
export const MAX_STRING_LENGTH = 20_000_000;

/** 超出 Jackson 的读取上限（嵌套深度、数字长度、名称与字符串长度）。 */
export class JavaJsonLimitError extends Error {
  constructor() {
    super('JSON 超出 Jackson 的读取上限');
    this.name = 'JavaJsonLimitError';
  }
}

/** JSON 语法错误。 */
export class JavaJsonSyntaxError extends Error {
  constructor() {
    super('JSON 格式不正确');
    this.name = 'JavaJsonSyntaxError';
  }
}

const MAX_SAFE_LONG = 9007199254740991n;

/** 一个 JSON 值在 Java 侧的对象。 */
export class JavaValue {
  static readonly NULL = new JavaValue('null');

  private constructor(
    readonly kind: JavaKind,
    private readonly payload: unknown = null,
    /** 数字在输入里的原文（Jackson `getValueAsString` 取输入文本）。 */
    private readonly literal: string | null = null,
  ) {}

  static string(text: string): JavaValue {
    return new JavaValue('string', text);
  }

  static bool(value: boolean): JavaValue {
    return new JavaValue('bool', value);
  }

  /** 整数：按大小为 int、long 或 bigint；source 是输入原文。 */
  static integer(value: bigint, source: string = value.toString()): JavaValue {
    const kind: JavaKind = value >= -2147483648n && value <= 2147483647n ? 'int' : value >= -(2n ** 63n) && value < 2n ** 63n ? 'long' : 'bigint';
    return new JavaValue(kind, value, source);
  }

  static double(value: number, source: string = javaDoubleString(value)): JavaValue {
    return new JavaValue('double', value, source);
  }

  /** 对象：Map 的迭代顺序即写出顺序，重复键由调用方按 Map#put 处理。 */
  static object(entries: Map<string, JavaValue>): JavaValue {
    return new JavaValue('object', entries);
  }

  static array(items: readonly JavaValue[]): JavaValue {
    return new JavaValue('array', items);
  }

  get isNull(): boolean {
    return this.kind === 'null';
  }

  /** Map#get：不是对象或没有该键时为 null。 */
  get(key: string): JavaValue {
    return this.kind === 'object' ? ((this.payload as Map<string, JavaValue>).get(key) ?? JavaValue.NULL) : JavaValue.NULL;
  }

  /** 对象的键，按 LinkedHashMap 的顺序；不是对象时为空。 */
  keys(): string[] {
    return this.kind === 'object' ? [...(this.payload as Map<string, JavaValue>).keys()] : [];
  }

  /** 对象或数组的成员数。 */
  get size(): number {
    if (this.kind === 'object') {
      return (this.payload as Map<string, JavaValue>).size;
    }
    return this.kind === 'array' ? (this.payload as readonly JavaValue[]).length : 0;
  }

  /** 数组的第 index 个值。 */
  at(index: number): JavaValue {
    return this.kind === 'array' ? ((this.payload as readonly JavaValue[])[index] ?? JavaValue.NULL) : JavaValue.NULL;
  }

  /** String 的内容；不是 String 时为 null。 */
  get text(): string | null {
    return this.kind === 'string' ? (this.payload as string) : null;
  }

  /** 数字在输入里的原文；不是数字时为 null。 */
  get numberSource(): string | null {
    return this.literal;
  }

  /** 返回把对象里已有键 key 的值换成 value 的副本（Map#put 已有键，位置不变）；不是对象或没有该键时原样返回。 */
  with(key: string, value: JavaValue): JavaValue {
    if (this.kind !== 'object') {
      return this;
    }
    const entries = this.payload as Map<string, JavaValue>;
    if (!entries.has(key)) {
      return this;
    }
    const copy = new Map(entries);
    copy.set(key, value);
    return JavaValue.object(copy);
  }

  /** yudao ObjectMapper 写出这个值的 JSON。 */
  toJson(): string {
    const out: string[] = [];
    this.writeJson(out);
    return out.join('');
  }

  private writeJson(out: string[]): void {
    switch (this.kind) {
      case 'null':
        out.push('null');
        break;
      case 'bool':
        out.push(this.payload === true ? 'true' : 'false');
        break;
      case 'string':
        out.push(quoteJson(this.payload as string));
        break;
      case 'int':
      case 'bigint':
        out.push((this.payload as bigint).toString());
        break;
      case 'long': {
        const value = this.payload as bigint;
        // NumberSerializer：只有开区间内的 Long 写成数字
        out.push(value > -MAX_SAFE_LONG && value < MAX_SAFE_LONG ? value.toString() : quoteJson(value.toString()));
        break;
      }
      case 'double': {
        const value = this.payload as number;
        const text = javaDoubleString(value);
        out.push(Number.isFinite(value) ? text : quoteJson(text));
        break;
      }
      case 'object': {
        out.push('{');
        let first = true;
        for (const [key, item] of this.payload as Map<string, JavaValue>) {
          if (!first) {
            out.push(',');
          }
          first = false;
          out.push(quoteJson(key), ':');
          item.writeJson(out);
        }
        out.push('}');
        break;
      }
      case 'array': {
        out.push('[');
        (this.payload as readonly JavaValue[]).forEach((item, index) => {
          if (index > 0) {
            out.push(',');
          }
          item.writeJson(out);
        });
        out.push(']');
        break;
      }
    }
  }

  /** `Object#toString`（String.valueOf）：null 为 "null"。 */
  toJavaString(): string {
    switch (this.kind) {
      case 'null':
        return 'null';
      case 'bool':
        return this.payload === true ? 'true' : 'false';
      case 'string':
        return this.payload as string;
      case 'int':
      case 'long':
      case 'bigint':
        return (this.payload as bigint).toString();
      case 'double':
        return javaDoubleString(this.payload as number);
      case 'object':
        // AbstractMap#toString
        return `{${[...(this.payload as Map<string, JavaValue>)].map(([key, item]) => `${key}=${item.toJavaString()}`).join(', ')}}`;
      case 'array':
        // AbstractCollection#toString
        return `[${(this.payload as readonly JavaValue[]).map((item) => item.toJavaString()).join(', ')}]`;
    }
  }
}

function isSpace(code: number): boolean {
  return code === 0x20 || code === 0x09 || code === 0x0a || code === 0x0d;
}

const IDENTIFIER_PART = /^[$_\p{L}\p{Nd}\p{Nl}\p{Mn}\p{Mc}\p{Pc}\p{Sc}\p{Cf}]$/u;

/** Java Character#isJavaIdentifierPart。 */
export function isJavaIdentifierPart(codePoint: number): boolean {
  if (codePoint <= 0x08 || (codePoint >= 0x0e && codePoint <= 0x1b) || (codePoint >= 0x7f && codePoint <= 0x9f)) {
    return true; // isIdentifierIgnorable
  }
  return IDENTIFIER_PART.test(String.fromCodePoint(codePoint));
}

class Parser {
  private pos = 0;
  private depth = 0;

  constructor(private readonly src: string) {}

  parseRoot(): JavaValue {
    this.skipSpace();
    if (this.pos >= this.src.length) {
      throw new JavaJsonSyntaxError(); // No content to map due to end-of-input
    }
    const scalar = !['{', '[', '"'].includes(this.src[this.pos] ?? '');
    const value = this.parseValue();
    // ReaderBasedJsonParser#_verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
    if (scalar && this.pos < this.src.length && !isSpace(this.src.charCodeAt(this.pos))) {
      throw new JavaJsonSyntaxError();
    }
    return value;
  }

  private skipSpace(): void {
    while (this.pos < this.src.length && isSpace(this.src.charCodeAt(this.pos))) {
      this.pos++;
    }
  }

  private parseValue(): JavaValue {
    const char = this.src[this.pos] ?? '';
    switch (char) {
      case '{':
        return this.parseObject();
      case '[':
        return this.parseArray();
      case '"':
        return JavaValue.string(this.parseString(MAX_STRING_LENGTH, false));
      case 't':
        return this.parseLiteral('true', JavaValue.bool(true));
      case 'f':
        return this.parseLiteral('false', JavaValue.bool(false));
      case 'n':
        return this.parseLiteral('null', JavaValue.NULL);
      default:
        if (char === '-' || (char >= '0' && char <= '9')) {
          return this.parseNumber();
        }
        throw new JavaJsonSyntaxError();
    }
  }

  private enter(): void {
    this.depth++;
    if (this.depth > MAX_DEPTH) {
      throw new JavaJsonLimitError();
    }
  }

  private parseObject(): JavaValue {
    this.enter();
    this.pos++; // {
    const entries = new Map<string, JavaValue>();
    this.skipSpace();
    if (this.src[this.pos] === '}') {
      this.pos++;
      this.depth--;
      return JavaValue.object(entries);
    }
    for (;;) {
      this.skipSpace();
      if (this.src[this.pos] !== '"') {
        throw new JavaJsonSyntaxError();
      }
      const key = this.parseString(MAX_NAME_BYTES, true);
      this.skipSpace();
      if (this.src[this.pos] !== ':') {
        throw new JavaJsonSyntaxError();
      }
      this.pos++;
      this.skipSpace();
      // LinkedHashMap#put：已有的键位置不变、值替换（Map#set 同样）
      entries.set(key, this.parseValue());
      this.skipSpace();
      const next = this.src[this.pos];
      this.pos++;
      if (next === '}') {
        this.depth--;
        return JavaValue.object(entries);
      }
      if (next !== ',') {
        throw new JavaJsonSyntaxError();
      }
    }
  }

  private parseArray(): JavaValue {
    this.enter();
    this.pos++; // [
    const items: JavaValue[] = [];
    this.skipSpace();
    if (this.src[this.pos] === ']') {
      this.pos++;
      this.depth--;
      return JavaValue.array(items);
    }
    for (;;) {
      this.skipSpace();
      items.push(this.parseValue());
      this.skipSpace();
      const next = this.src[this.pos];
      this.pos++;
      if (next === ']') {
        this.depth--;
        return JavaValue.array(items);
      }
      if (next !== ',') {
        throw new JavaJsonSyntaxError();
      }
    }
  }

  /** true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。 */
  private parseLiteral(word: string, value: JavaValue): JavaValue {
    const end = this.pos + word.length;
    if (this.src.slice(this.pos, end) !== word) {
      throw new JavaJsonSyntaxError();
    }
    if (end < this.src.length && isJavaIdentifierPart(this.src.codePointAt(end) ?? 0)) {
      throw new JavaJsonSyntaxError();
    }
    this.pos = end;
    return value;
  }

  /**
   * 字符串：名称按解码后的 UTF-8 字节数计（Spring 按字节把请求体交给 Jackson 的 UTF8StreamJsonParser：ASCII 50000、
   * 中文 16666、emoji 12500 个为止），值按 UTF-16 码元计。
   */
  private parseString(limit: number, isName: boolean): string {
    this.pos++; // "
    const parts: string[] = [];
    let start = this.pos;
    for (;;) {
      if (this.pos >= this.src.length) {
        throw new JavaJsonSyntaxError();
      }
      const code = this.src.charCodeAt(this.pos);
      if (code === 0x22) {
        parts.push(this.src.slice(start, this.pos));
        this.pos++;
        const text = parts.join('');
        if (isName ? Buffer.byteLength(text, 'utf8') > limit : text.length > limit) {
          throw new JavaJsonLimitError();
        }
        return text;
      }
      if (code < 0x20) {
        throw new JavaJsonSyntaxError(); // 未转义的控制字符
      }
      if (code !== 0x5c) {
        this.pos++;
        continue;
      }
      parts.push(this.src.slice(start, this.pos));
      this.pos++;
      const escape = this.src[this.pos] ?? '';
      this.pos++;
      switch (escape) {
        case '"':
        case '\\':
        case '/':
          parts.push(escape);
          break;
        case 'b':
          parts.push('\b');
          break;
        case 'f':
          parts.push('\f');
          break;
        case 'n':
          parts.push('\n');
          break;
        case 'r':
          parts.push('\r');
          break;
        case 't':
          parts.push('\t');
          break;
        case 'u': {
          const hex = this.src.slice(this.pos, this.pos + 4);
          if (!/^[0-9A-Fa-f]{4}$/.test(hex)) {
            throw new JavaJsonSyntaxError();
          }
          this.pos += 4;
          parts.push(String.fromCharCode(parseInt(hex, 16)));
          break;
        }
        default:
          throw new JavaJsonSyntaxError();
      }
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

  /** JsonParser#getNumberType：整数按能装下的最小类型（int、long、BigInteger），其余为 double。 */
  private parseNumber(): JavaValue {
    const start = this.pos;
    if (this.src[this.pos] === '-') {
      this.pos++;
    }
    const intStart = this.pos;
    const intLength = this.digits();
    if (intLength === 0 || (intLength > 1 && this.src[intStart] === '0')) {
      throw new JavaJsonSyntaxError();
    }
    let floating = false;
    let fracLength = 0;
    let expLength = 0;
    if (this.src[this.pos] === '.') {
      floating = true;
      this.pos++;
      fracLength = this.digits();
      if (fracLength === 0) {
        throw new JavaJsonSyntaxError();
      }
    }
    if (this.src[this.pos] === 'e' || this.src[this.pos] === 'E') {
      floating = true;
      this.pos++;
      if (this.src[this.pos] === '+' || this.src[this.pos] === '-') {
        this.pos++;
      }
      expLength = this.digits();
      if (expLength === 0) {
        throw new JavaJsonSyntaxError();
      }
    }
    if (intLength + fracLength + expLength > MAX_NUMBER_LENGTH) {
      throw new JavaJsonLimitError();
    }
    const literal = this.src.slice(start, this.pos);
    // 溢出的 double 为 ±Infinity（Number 同样），输出时按字符串
    return floating ? JavaValue.double(Number(literal), literal) : JavaValue.integer(BigInt(literal), literal);
  }
}

/**
 * 读取第一个根值（其后的文本忽略）。语法错误抛 {@link JavaJsonSyntaxError}，超出 Jackson 的读取上限抛
 * {@link JavaJsonLimitError}。深度从根值起算：请求体根对象为第 1 层，其成员里的对象为第 2 层。
 */
export function parseJavaJson(text: string): JavaValue {
  return new Parser(text).parseRoot();
}

/** StdDeserializer#_isBlank：每个字符都不大于 U+0020（含空串）。 */
export function jacksonBlank(text: string): boolean {
  for (let i = 0; i < text.length; i++) {
    if (text.charCodeAt(i) > 0x20) {
      return false;
    }
  }
  return true;
}
