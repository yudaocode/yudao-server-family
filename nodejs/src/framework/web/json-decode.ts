/**
 * 请求体 JSON 的读取，按 Spring 6.2 RequestResponseBodyMethodProcessor + Jackson 2.21 默认配置的可观察结果：
 *
 * - 解析阶段保留数字字面量原文（JSON.parse reviver 的 `context.source`），不在进入 DTO 前丢精度；
 * - 开头的 UTF-8 BOM 跳过；空请求体与 `null` 是「request body 缺失」；只有空白是「请求参数类型错误」；
 * - 语法错误按系统异常；根值之后的多余输入不解析（Jackson 读完根值即停）；
 * - 同名成员 JSON.parse 取最后一个（Jackson 依次赋值，最后一个生效；前一个的类型错误 Jackson 会报，这里不报，
 *   记在 nodejs/AGENTS.md「与 Java 的差异」）。
 *
 * 字段的标量转换按 DTO 字段的 Java 类型（json-fields.ts），见 `coerceField`。
 */
import { SystemError, typeMismatch } from '../exception/service-exception.js';
import { javaTrim } from '../lang/java-string.js';

/** 保留原文的 JSON 数字。 */
export class JsonNumber {
  constructor(readonly source: string) {}

  get isInteger(): boolean {
    return /^-?\d+$/.test(this.source);
  }
}

export type JsonValue = null | boolean | string | JsonNumber | JsonValue[] | { [key: string]: JsonValue };

/** 请求体缺失（Required request body is missing）。 */
export const bodyMissing = (): Error => typeMismatch(' request body 缺失');

type Reviver = (this: unknown, key: string, value: unknown, context?: { source?: string }) => unknown;

function parseWithSource(text: string): JsonValue {
  const reviver: Reviver = (_key, value, context) => {
    if (typeof value === 'number') {
      return new JsonNumber(context?.source ?? String(value));
    }
    return value;
  };
  return JSON.parse(text, reviver as (key: string, value: unknown) => unknown) as JsonValue;
}

/** 找到第一个完整 JSON 值的结尾位置（只用于丢弃根值之后的多余输入），找不到时为 -1。 */
function endOfFirstValue(text: string): number {
  let index = 0;
  while (index < text.length && /[ \t\n\r]/.test(text[index] ?? '')) {
    index++;
  }
  const first = text[index];
  if (first !== '{' && first !== '[') {
    // 标量根值：交给 JSON.parse 判断，不做截断
    return -1;
  }
  let depth = 0;
  let inString = false;
  for (; index < text.length; index++) {
    const char = text[index];
    if (inString) {
      if (char === '\\') {
        index++;
      } else if (char === '"') {
        inString = false;
      }
      continue;
    }
    if (char === '"') {
      inString = true;
    } else if (char === '{' || char === '[') {
      depth++;
    } else if (char === '}' || char === ']') {
      depth--;
      if (depth === 0) {
        return index + 1;
      }
    }
  }
  return -1;
}

/**
 * 解析请求体字节。返回 JSON 值；body 缺失、只有空白、语法错误按 Java 的对应分支抛出。
 */
export function decodeJsonBytes(bytes: Buffer): JsonValue {
  let text = bytes.toString('utf8');
  if (text.charCodeAt(0) === 0xfeff) {
    text = text.slice(1);
  }
  if (text === '') {
    throw bodyMissing();
  }
  if (/^[ \t\n\r]*$/.test(text)) {
    // Jackson：No content to map due to end-of-input（MismatchedInputException，路径为空）
    throw typeMismatch();
  }
  let value: JsonValue;
  try {
    value = parseWithSource(text);
  } catch (error) {
    const end = endOfFirstValue(text);
    if (end < 0 || end === text.length) {
      throw new SystemError('请求体 JSON 格式不正确', { cause: error });
    }
    try {
      value = parseWithSource(text.slice(0, end));
    } catch (inner) {
      throw new SystemError('请求体 JSON 格式不正确', { cause: inner });
    }
  }
  if (value === null) {
    throw bodyMissing();
  }
  return value;
}

/** DTO 字段的 Java 类型。 */
export type FieldKind = 'string' | 'integer' | 'long' | 'boolean' | 'any';

const INTEGER_MIN = -2147483648n;
const INTEGER_MAX = 2147483647n;
const LONG_MIN = -9223372036854775808n;
const LONG_MAX = 9223372036854775807n;

/** Java Character#digit(ch, 10) 在 BMP 内的十进制数字（Unicode Nd）；不是数字时为 -1。 */
function javaDigit(char: string): number {
  const codePoint = char.codePointAt(0) ?? 0;
  if (codePoint > 0xffff || !/^\p{Nd}$/u.test(char)) {
    return -1;
  }
  // Nd 字符以 0–9 连续成组排列，组的起点按 10 对齐：向前数连续的 Nd 字符个数取模
  let steps = 0;
  while (/^\p{Nd}$/u.test(String.fromCodePoint(codePoint - steps - 1))) {
    steps++;
  }
  return steps % 10;
}

/** Integer.parseInt / Long.parseLong：可带一个 +/-，BMP 内的 Unicode 十进制数字都算；不合法或越界时为 null。 */
export function javaParseInteger(text: string, min: bigint, max: bigint): bigint | null {
  let index = 0;
  let negative = false;
  if (text[0] === '+' || text[0] === '-') {
    negative = text[0] === '-';
    index = 1;
  }
  if (index >= text.length) {
    return null;
  }
  let value = 0n;
  for (const char of text.slice(index)) {
    const digit = javaDigit(char);
    if (digit < 0) {
      return null;
    }
    value = value * 10n + BigInt(digit);
  }
  if (negative) {
    value = -value;
  }
  return value < min || value > max ? null : value;
}

function isContainer(value: JsonValue): boolean {
  return Array.isArray(value) || (typeof value === 'object' && value !== null && !(value instanceof JsonNumber));
}

function coerceInteger(value: JsonValue, path: string, min: bigint, max: bigint): bigint | null {
  if (value === null) {
    return null;
  }
  if (value instanceof JsonNumber) {
    if (value.isInteger) {
      const parsed = BigInt(value.source);
      if (parsed < min || parsed > max) {
        throw new SystemError(`字段 ${path} 的整数超出范围`);
      }
      return parsed;
    }
    const double = Number(value.source);
    if (!Number.isFinite(double) || double < Number(min) || double > Number(max)) {
      throw new SystemError(`字段 ${path} 的数值超出范围`);
    }
    const truncated = BigInt(Math.trunc(double));
    return truncated > max ? max : truncated < min ? min : truncated;
  }
  if (typeof value === 'string') {
    const trimmed = javaTrim(value);
    if (trimmed === '' || trimmed === 'null') {
      return null;
    }
    const parsed = javaParseInteger(trimmed, min, max);
    if (parsed === null) {
      throw typeMismatch(trimmed);
    }
    return parsed;
  }
  // 布尔、对象、数组：MismatchedInputException，报字段路径
  throw typeMismatch(path);
}

function coerceBoolean(value: JsonValue, path: string): boolean | null {
  if (value === null || typeof value === 'boolean') {
    return value;
  }
  if (value instanceof JsonNumber) {
    if (!value.isInteger) {
      throw typeMismatch(path);
    }
    return BigInt(value.source) !== 0n;
  }
  if (typeof value === 'string') {
    const trimmed = javaTrim(value);
    if (trimmed === '' || trimmed === 'null') {
      return null;
    }
    if (trimmed === 'true' || trimmed === 'True' || trimmed === 'TRUE') {
      return true;
    }
    if (trimmed === 'false' || trimmed === 'False' || trimmed === 'FALSE') {
      return false;
    }
    throw typeMismatch(trimmed);
  }
  throw typeMismatch(path);
}

function coerceString(value: JsonValue, path: string): string | null {
  if (value === null || typeof value === 'string') {
    return value;
  }
  if (value instanceof JsonNumber) {
    return value.source;
  }
  if (typeof value === 'boolean') {
    return value ? 'true' : 'false';
  }
  throw typeMismatch(path);
}

/** 按字段的 Java 类型做 Jackson 默认的标量转换；类型不符时按 Java 的分支抛出。 */
export function coerceField(kind: FieldKind, value: JsonValue, path: string): unknown {
  switch (kind) {
    case 'string':
      return coerceString(value, path);
    case 'integer': {
      const parsed = coerceInteger(value, path, INTEGER_MIN, INTEGER_MAX);
      return parsed === null ? null : Number(parsed);
    }
    case 'long':
      return coerceInteger(value, path, LONG_MIN, LONG_MAX);
    case 'boolean':
      return coerceBoolean(value, path);
    case 'any':
      return value;
  }
}

/** 根值必须是对象（POJO），否则 MismatchedInputException（路径为空）。 */
export function requireObject(value: JsonValue): { [key: string]: JsonValue } {
  if (!isContainer(value) || Array.isArray(value)) {
    throw typeMismatch();
  }
  return value as { [key: string]: JsonValue };
}
