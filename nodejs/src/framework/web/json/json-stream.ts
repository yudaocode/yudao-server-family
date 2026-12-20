/**
 * `@RequestBody` 的 JSON 按 Jackson 的方式边读边绑定（BeanDeserializer 逐个记号读取）：
 *
 * - 根值：空请求体与 `null` 是「request body 缺失」，只有空白是「请求参数类型错误」；数组、数字、true、false、非空白字符串
 *   在起始记号上就是类型不匹配（MismatchedInputException，路径为空），不再往后读；空白字符串是 InvalidFormatException
 *   （「请求参数类型错误:」）。根是数字时其后必须是空白或结束（`_verifyRootSpace`），true/false/null 之后紧跟 Java 标识符
 *   字符是非法记号；
 * - 对象成员按请求体里的先后逐个转换、赋值：先出现的错误先报（重复的键逐次绑定，前一次的类型错误照报），之后才出现的
 *   语法错误不报；成员的值以 `{`、`[` 开始而目标类型不收时，在起始记号上就报类型错误；
 * - 未知的成员照常读完（跳过时同样检查语法与 Jackson 的读取上限）；根值之后的内容不读；
 * - 语法错误与超出 StreamReadConstraints 上限（嵌套 1000 层、数字 1000 位、名称 50000 字节、字符串 2000 万字符）按系统异常。
 */
import { invalidFormat, SystemError, typeMismatch } from '../../common/exception/service-exception.js';
import {
  isJavaIdentifierPart,
  jacksonBlank,
  MAX_DEPTH,
  MAX_NAME_BYTES,
  MAX_NUMBER_LENGTH,
  MAX_STRING_LENGTH,
} from '../../common/util/json/json-value.js';
import { bodyMissing, coerceField, type FieldKind, JsonNumber, type JsonValue } from './json-decode.js';

function syntaxError(): SystemError {
  return new SystemError('请求体 JSON 格式不正确');
}

function limitError(): SystemError {
  return new SystemError('请求体 JSON 超出 Jackson 的读取上限');
}

function isSpace(code: number): boolean {
  return code === 0x20 || code === 0x09 || code === 0x0a || code === 0x0d;
}

/** 请求体文本上的读取位置。 */
export class JsonCursor {
  pos = 0;
  private depth = 0;

  constructor(readonly src: string) {}

  skipSpace(): void {
    while (this.pos < this.src.length && isSpace(this.src.charCodeAt(this.pos))) {
      this.pos++;
    }
  }

  /** 跳过空白后的下一个字符；结束时为 ''。 */
  peek(): string {
    this.skipSpace();
    return this.src[this.pos] ?? '';
  }

  enter(): void {
    this.depth++;
    if (this.depth > MAX_DEPTH) {
      throw limitError();
    }
  }

  leave(): void {
    this.depth--;
  }

  /** 读一个完整的值（对象重复的键取最后一个）。 */
  readValue(): JsonValue {
    const char = this.peek();
    switch (char) {
      case '{':
        return this.readObject();
      case '[':
        return this.readArray();
      case '"':
        return this.readString(false);
      case 't':
        return this.readLiteral('true', true);
      case 'f':
        return this.readLiteral('false', false);
      case 'n':
        return this.readLiteral('null', null);
      default:
        if (char === '-' || (char >= '0' && char <= '9')) {
          return this.readNumber();
        }
        throw syntaxError();
    }
  }

  private readObject(): JsonValue {
    this.enter();
    this.pos++;
    const object: { [key: string]: JsonValue } = {};
    if (this.peek() === '}') {
      this.pos++;
      this.leave();
      return object;
    }
    for (;;) {
      const key = this.readKey();
      // 与 JSON.parse 一样建自有属性（`__proto__` 不改原型）
      Object.defineProperty(object, key, { value: this.readValue(), enumerable: true, writable: true, configurable: true });
      if (this.endOfMembers('}')) {
        this.leave();
        return object;
      }
    }
  }

  private readArray(): JsonValue {
    this.enter();
    this.pos++;
    const items: JsonValue[] = [];
    if (this.peek() === ']') {
      this.pos++;
      this.leave();
      return items;
    }
    for (;;) {
      items.push(this.readValue());
      if (this.endOfMembers(']')) {
        this.leave();
        return items;
      }
    }
  }

  /** 成员名与其后的 `:`。 */
  readKey(): string {
    if (this.peek() !== '"') {
      throw syntaxError();
    }
    const key = this.readString(true);
    if (this.peek() !== ':') {
      throw syntaxError();
    }
    this.pos++;
    return key;
  }

  /** 一个成员之后：`,` 继续（返回 false），close 结束（返回 true），其它字符是语法错误。 */
  endOfMembers(close: string): boolean {
    const next = this.peek();
    this.pos++;
    if (next === close) {
      return true;
    }
    if (next !== ',') {
      throw syntaxError();
    }
    return false;
  }

  /** true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。 */
  readLiteral<T extends boolean | null>(word: string, value: T): T {
    const end = this.pos + word.length;
    if (this.src.slice(this.pos, end) !== word) {
      throw syntaxError();
    }
    if (end < this.src.length && isJavaIdentifierPart(this.src.codePointAt(end) ?? 0)) {
      throw syntaxError();
    }
    this.pos = end;
    return value;
  }

  /** 字符串：名称按 UTF-8 字节数计上限，值按 UTF-16 码元计。 */
  readString(isName: boolean): string {
    this.pos++;
    const parts: string[] = [];
    let start = this.pos;
    for (;;) {
      if (this.pos >= this.src.length) {
        throw syntaxError();
      }
      const code = this.src.charCodeAt(this.pos);
      if (code === 0x22) {
        parts.push(this.src.slice(start, this.pos));
        this.pos++;
        const text = parts.join('');
        if (isName ? Buffer.byteLength(text, 'utf8') > MAX_NAME_BYTES : text.length > MAX_STRING_LENGTH) {
          throw limitError();
        }
        return text;
      }
      if (code < 0x20) {
        throw syntaxError();
      }
      if (code !== 0x5c) {
        this.pos++;
        continue;
      }
      parts.push(this.src.slice(start, this.pos));
      this.pos++;
      const escape = this.src[this.pos] ?? '';
      this.pos++;
      const simple: Record<string, string> = { '"': '"', '\\': '\\', '/': '/', b: '\b', f: '\f', n: '\n', r: '\r', t: '\t' };
      if (escape in simple) {
        parts.push(simple[escape]!);
      } else if (escape === 'u') {
        const hex = this.src.slice(this.pos, this.pos + 4);
        if (!/^[0-9A-Fa-f]{4}$/.test(hex)) {
          throw syntaxError();
        }
        this.pos += 4;
        parts.push(String.fromCharCode(parseInt(hex, 16)));
      } else {
        throw syntaxError();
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

  /** 数字（不允许前导零、`+`、`.5`、`1.`），保留原文。 */
  readNumber(): JsonNumber {
    const start = this.pos;
    if (this.src[this.pos] === '-') {
      this.pos++;
    }
    const intStart = this.pos;
    const intLength = this.digits();
    if (intLength === 0 || (intLength > 1 && this.src[intStart] === '0')) {
      throw syntaxError();
    }
    let fracLength = 0;
    let expLength = 0;
    if (this.src[this.pos] === '.') {
      this.pos++;
      fracLength = this.digits();
      if (fracLength === 0) {
        throw syntaxError();
      }
    }
    if (this.src[this.pos] === 'e' || this.src[this.pos] === 'E') {
      this.pos++;
      if (this.src[this.pos] === '+' || this.src[this.pos] === '-') {
        this.pos++;
      }
      expLength = this.digits();
      if (expLength === 0) {
        throw syntaxError();
      }
    }
    if (intLength + fracLength + expLength > MAX_NUMBER_LENGTH) {
      throw limitError();
    }
    return new JsonNumber(this.src.slice(start, this.pos));
  }
}

/** 一个 DTO 字段的绑定方式：Java 类型与（嵌套对象的）读取。 */
export interface StreamField {
  readonly name: string;
  readonly kind: FieldKind;
}

/** 集合字段（Set<Long>、List<String>）的成员类型。 */
function elementKind(kind: FieldKind): FieldKind {
  return kind === 'longSet' ? 'long' : 'string';
}

/** 读一个成员的值并按字段类型转换；起始记号就不匹配时不读这个值。 */
function readField(cursor: JsonCursor, field: StreamField, path: string): unknown {
  const start = cursor.peek();
  const kind = field.kind;
  if (start === '{' || start === '[') {
    switch (kind) {
      case 'string':
      case 'integer':
      case 'long':
      case 'boolean':
        throw typeMismatch(path);
      case 'dateTime':
        // TimestampLocalDateTimeDeserializer 取起始记号的文本解析，失败按系统异常
        throw new SystemError(`字段 ${path} 的日期时间不是标量`);
      case 'longSet':
      case 'stringList':
        if (start === '{') {
          throw typeMismatch(path);
        }
        return readCollection(cursor, kind, path);
      case 'localDate':
        if (start === '{') {
          throw typeMismatch(path);
        }
        return coerceField(kind, cursor.readValue(), path);
      case 'any':
        return cursor.readValue();
    }
  }
  return coerceField(kind, cursor.readValue(), path);
}

/** Set<Long>、List<String>：成员逐个转换，先出现的错误先报；成员是对象、数组时在起始记号上报类型错误。 */
function readCollection(cursor: JsonCursor, kind: FieldKind, path: string): unknown[] {
  cursor.enter();
  cursor.pos++;
  const items: unknown[] = [];
  if (cursor.peek() === ']') {
    cursor.pos++;
    cursor.leave();
    return items;
  }
  for (let index = 0; ; index++) {
    const start = cursor.peek();
    const itemPath = `${path}[${index}]`;
    if (start === '{' || start === '[') {
      throw typeMismatch(itemPath);
    }
    items.push(coerceField(elementKind(kind), cursor.readValue(), itemPath));
    if (cursor.endOfMembers(']')) {
      cursor.leave();
      return items;
    }
  }
}

/**
 * 读取请求体文本的根对象并逐个成员绑定：assign 收到字段名与转换好的值（重复的键逐次调用）。返回前不读根值之后的内容。
 */
export function bindJsonObjectStream(text: string, fields: readonly StreamField[], assign: (name: string, value: unknown) => void): void {
  const src = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  if (src === '') {
    throw bodyMissing();
  }
  const cursor = new JsonCursor(src);
  const start = cursor.peek();
  switch (start) {
    case '':
      // No content to map due to end-of-input（MismatchedInputException，路径为空）
      throw typeMismatch();
    case '{':
      break;
    case '[':
      throw typeMismatch();
    case '"': {
      const value = cursor.readString(false);
      // BeanDeserializer#_deserializeFromString：空白字符串按空串强制转换失败（InvalidFormatException），其余没有字符串构造器
      throw jacksonBlank(value) ? invalidFormat('') : typeMismatch();
    }
    case 't':
    case 'f':
      cursor.readLiteral(start === 't' ? 'true' : 'false', start === 't');
      throw typeMismatch();
    case 'n':
      cursor.readLiteral('null', null);
      throw bodyMissing();
    default:
      if (start === '-' || (start >= '0' && start <= '9')) {
        cursor.readNumber();
        // ReaderBasedJsonParser#_verifyRootSpace：根值是数字时其后必须是空白或结束
        if (cursor.pos < cursor.src.length && !isSpace(cursor.src.charCodeAt(cursor.pos))) {
          throw syntaxError();
        }
        throw typeMismatch();
      }
      throw syntaxError();
  }
  cursor.enter();
  cursor.pos++;
  if (cursor.peek() === '}') {
    return;
  }
  for (;;) {
    const key = cursor.readKey();
    const field = fields.find((item) => item.name === key);
    if (field === undefined) {
      cursor.readValue();
    } else {
      assign(field.name, readField(cursor, field, key));
    }
    if (cursor.endOfMembers('}')) {
      return;
    }
  }
}
