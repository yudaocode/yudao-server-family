/**
 * 请求体 JSON 的读取，按 Spring 6.2 RequestResponseBodyMethodProcessor + Jackson 2.21 默认配置的可观察结果：
 *
 * - 解析阶段保留数字字面量原文（JSON.parse reviver 的 `context.source`），不在进入 DTO 前丢精度；
 * - 开头的 UTF-8 BOM 跳过；空请求体与 `null` 是「request body 缺失」；只有空白是「请求参数类型错误」；
 * - 语法错误按系统异常；根值之后的多余输入不解析（Jackson 读完根值即停）；
 * - 同名成员 JSON.parse 取最后一个。`@RequestBody` 不走这里，由 json-stream.ts 按 Jackson 边读边绑定（前一个同名成员的
 *   类型错误照报）；这里只用于 WebSocket 消息等整体读取的场合。
 *
 * 字段的标量转换按 DTO 字段的 Java 类型（json-fields.ts），见 `coerceField`。
 */
import { invalidFormat, SystemError, typeMismatch } from '../../common/exception/service-exception.js';
import { isBlank, javaTrim } from '../../common/util/string/string.js';
import { LocalDate } from '../../common/util/date/local-date.js';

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
export type FieldKind = 'string' | 'integer' | 'long' | 'boolean' | 'longSet' | 'stringList' | 'dateTime' | 'localDate' | 'any';

/**
 * LocalDateTime 字段的绑定结果：毫秒时间戳与带偏移的 ISO 文本是时刻（Date，毫秒以下的微秒另存），其余是服务端时区的本地时间文本
 * （`yyyy-MM-dd HH:mm:ss[.fffffffff]`）。换算成库里的本地时间用 `localDateTimeText`。
 */
export type DateTimeInput = Date | string | { readonly instant: Date; readonly subMillisMicros: number };

/** 绑定得到的 LocalDateTime 换算成服务端时区的本地时间文本（写 datetime 列）。 */
export function localDateTimeText(input: DateTimeInput, clock: { format(date: Date): string }): string {
  if (typeof input === 'string') {
    return input;
  }
  return input instanceof Date ? clock.format(input) : clock.format(input.instant) + String(input.subMillisMicros).padStart(3, '0');
}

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

/**
 * DateTimeFormatter.ISO_DATE_TIME：整体不区分大小写（分隔符 `t`、偏移 `z` 都认），偏移之后可带 `[区域名]`（区分大小写），
 * 区域名只能跟在偏移后面。小数点之后 0～9 位。
 */
const ISO_DATE_TIME =
  /^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{0,9}))?)?(?:(Z|z|[+-]\d{2}:\d{2}(?::\d{2})?)(?:\[([^\]]*)\])?)?$/;

/**
 * appendZoneRegionId 能解析的区域名（ZoneId.of 认得的 tzdb 名称，区分大小写）。Intl 认名称时不区分大小写并把别名换成
 * 规范名：与规范名完全一致的直接认；别名（如 Asia/Kolkata 与 Asia/Calcutta 互为别名）要求每段以大写字母开头，tzdb 的
 * 名称都是这样，`utc`、`asia/tokyo` 这类小写写法 Java 不认。
 */
function isZoneRegionId(id: string): boolean {
  if (!/^[A-Za-z][A-Za-z0-9~/._+-]*$/.test(id)) {
    return false;
  }
  let resolved: string;
  try {
    resolved = new Intl.DateTimeFormat('en-US', { timeZone: id }).resolvedOptions().timeZone;
  } catch {
    return false;
  }
  return resolved === id || id.split('/').every((segment) => /^[A-Z]/.test(segment));
}
const COMMON_DATE_TIME = /^(\d{4})([-/])(\d{2})\2(\d{2})(?: (\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?$/;
const MAX_DATE_MILLIS = 8_640_000_000_000_000n;

function validLocal(year: string, month: string, day: string, hour: string, minute: string, second: string): boolean {
  const [y, mo, d, h, mi, s] = [year, month, day, hour, minute, second].map(Number) as [
    number,
    number,
    number,
    number,
    number,
    number,
  ];
  const date = new Date(Date.UTC(2000, mo - 1, d));
  date.setUTCFullYear(y);
  return (
    mo >= 1 && mo <= 12 && date.getUTCMonth() === mo - 1 && date.getUTCDate() === d && h <= 23 && mi <= 59 && s <= 59
  );
}

function offsetMillis(offset: string): number {
  if (offset === 'Z' || offset === 'z') {
    return 0;
  }
  const sign = offset.startsWith('-') ? -1 : 1;
  const [h = 0, m = 0, s = 0] = offset.slice(1).split(':').map(Number);
  const seconds = (h * 60 + m) * 60 + s;
  // ZoneOffset.ofHoursMinutesSeconds：分、秒不超过 59，总偏移不超过 ±18:00（±18:01 不合法）
  if (m > 59 || s > 59 || seconds > 18 * 3600) {
    throw new SystemError('日期时间的偏移不合法');
  }
  return sign * seconds * 1000;
}

/**
 * TimestampLocalDateTimeDeserializer：空白为 null；`-?\d+` 是毫秒时间戳；含 `T` 按 ISO_DATE_TIME（带偏移是时刻，
 * 不带是本地时间）；其余按 hutool DateUtil.parse 的常见格式（与 Go 实现取同一子集：`yyyy-MM-dd[ HH:mm[:ss[.f]]]`、
 * `yyyy/MM/dd[ HH:mm:ss]`）。无法解析时按系统异常；对象与数组同样按系统异常。
 */
function coerceDateTime(value: JsonValue, path: string): DateTimeInput | null {
  let text: string;
  if (value === null) {
    return null;
  } else if (typeof value === 'string') {
    text = value;
  } else if (value instanceof JsonNumber) {
    text = value.source;
  } else if (typeof value === 'boolean') {
    text = String(value);
  } else {
    throw new SystemError(`字段 ${path} 的日期时间不是标量`);
  }
  // StrUtil.isBlank：全角空格等 hutool 空白字符组成的文本也是缺值（之后 @NotNull 按参数错误报告）
  if (isBlank(text)) {
    return null;
  }
  text = javaTrim(text);
  if (/^-?\d+$/.test(text)) {
    const millis = BigInt(text);
    if (millis < LONG_MIN || millis > LONG_MAX) {
      throw new SystemError(`字段 ${path} 的毫秒时间戳超出 Long 范围`);
    }
    if (millis < -MAX_DATE_MILLIS || millis > MAX_DATE_MILLIS) {
      throw new SystemError(`字段 ${path} 的毫秒时间戳超出支持的范围`);
    }
    return new Date(Number(millis));
  }
  if (text.includes('T')) {
    const match = ISO_DATE_TIME.exec(text);
    if (!match) {
      throw new SystemError(`字段 ${path} 的日期时间无法解析`);
    }
    const [, y, mo, d, h, mi, s = '00', fraction, offset, zone] = match as unknown as string[];
    // 偏移与区域名同时给出时 parseBest 按偏移换算时刻（Parsed#resolveInstant），区域名只需能解析
    if (zone !== undefined && !isZoneRegionId(zone)) {
      throw new SystemError(`字段 ${path} 的日期时间区域名无法解析`);
    }
    if (!validLocal(y!, mo!, d!, h!, mi!, s)) {
      throw new SystemError(`字段 ${path} 的日期时间无法解析`);
    }
    const local = `${y}-${mo}-${d} ${h}:${mi}:${s}${fraction ? `.${fraction}` : ''}`;
    if (offset === undefined) {
      return local;
    }
    // JDBC 把纳秒四舍五入到微秒。先设好实际年份再加毫秒，避免从 12 月 31 日进位后年份被覆盖。
    const micros = fraction ? Math.round(Number(fraction.padEnd(9, '0')) / 1000) : 0;
    const naive = new Date(Date.UTC(2000, Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s)));
    naive.setUTCFullYear(Number(y));
    const instant = new Date(naive.getTime() - offsetMillis(offset) + Math.trunc(micros / 1000));
    const subMillisMicros = micros % 1000;
    return subMillisMicros === 0 ? instant : { instant, subMillisMicros };
  }
  const match = COMMON_DATE_TIME.exec(text);
  if (!match) {
    throw new SystemError(`字段 ${path} 的日期时间无法解析`);
  }
  const [, y, separator, mo, d, h = '00', mi = '00', s, fraction] = match as unknown as string[];
  // `/` 分隔时只有 `yyyy/MM/dd` 与 `yyyy/MM/dd HH:mm:ss`
  if (separator === '/' && match[5] !== undefined && s === undefined) {
    throw new SystemError(`字段 ${path} 的日期时间无法解析`);
  }
  if (!validLocal(y!, mo!, d!, h, mi, s ?? '00')) {
    throw new SystemError(`字段 ${path} 的日期时间无法解析`);
  }
  return `${y}-${mo}-${d} ${h}:${mi}:${s ?? '00'}${fraction ? `.${fraction}` : ''}`;
}

/** ISO_LOCAL_DATE_TIME（年份四位）：`HH:mm[:ss[.f]]`，小数 0～9 位（小数点后可以没有数字）。 */
const ISO_LOCAL_DATE_TIME = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{0,9})?)?$/;

/** 整数 JSON 数字在 int 范围内的值；不是整数为 undefined，越界为 null。 */
function intToken(value: JsonValue | undefined): number | null | undefined {
  if (!(value instanceof JsonNumber) || !value.isInteger) {
    return undefined;
  }
  const parsed = BigInt(value.source);
  return parsed < INTEGER_MIN || parsed > INTEGER_MAX ? null : Number(parsed);
}

/**
 * LocalDate 字段（Java 基线 9be291b8 注册的 jsr310 LocalDateDeserializer.INSTANCE，逐条对照 Jackson 2.21.4 实跑，探针在
 * `output/family-six-system-infra.PUzvG2/nodejs/codegen-localdate/`）：
 * - 字符串先 String#trim，空串为 null；第 11 个字符是 `T` 时去掉末尾的一个 `Z` 后按 ISO_LOCAL_DATE_TIME 解析、只取日期，
 *   否则按 ISO_LOCAL_DATE；失败是 InvalidFormatException，「请求参数类型错误:去空白后的原文」。`yyyy-MM-dd HH:mm:ss`、
 *   带偏移的写法都不接受。带符号的扩展年份 Java 接受，写库时数据库报错，这里按系统异常；
 * - 整数是纪元日（LocalDate.ofEpochDay，毫秒时间戳超出范围），超出 long 或纪元日范围按系统异常；小数、布尔、对象是
 *   MismatchedInputException，「请求参数类型错误:字段路径」；
 * - 数组 `[年, 月, 日]`：空数组为 null；首项不是整数、项数不是 3 按 MismatchedInputException；月、日不是整数（Java 读成 -1）、
 *   超出 int 或日期不合法按系统异常。
 */
function coerceLocalDate(value: JsonValue, path: string): LocalDate | null {
  if (value === null) {
    return null;
  }
  if (typeof value === 'string') {
    const text = javaTrim(value);
    if (text === '') {
      return null;
    }
    let date: LocalDate | null;
    if (text.length > 10 && text[10] === 'T') {
      const match = ISO_LOCAL_DATE_TIME.exec(text.endsWith('Z') ? text.slice(0, -1) : text);
      date = match === null ? null : LocalDate.of(Number(match[1]), Number(match[2]), Number(match[3]));
      if (date !== null && (Number(match?.[4]) > 23 || Number(match?.[5]) > 59 || Number(match?.[6] ?? 0) > 59)) {
        date = null;
      }
    } else {
      date = LocalDate.parse(text);
      if (date !== null && (date.year < 0 || date.year > 9999)) {
        throw new SystemError(`字段 ${path} 的日期超出数据库 DATE 的范围`);
      }
    }
    if (date === null) {
      throw typeMismatch(text);
    }
    return date;
  }
  if (value instanceof JsonNumber) {
    if (!value.isInteger) {
      throw typeMismatch(path);
    }
    const epochDay = BigInt(value.source);
    if (epochDay < LONG_MIN || epochDay > LONG_MAX) {
      throw new SystemError(`字段 ${path} 的纪元日超出 Long 范围`);
    }
    const date = LocalDate.ofEpochDay(Number(epochDay));
    if (date === null) {
      throw new SystemError(`字段 ${path} 的纪元日超出 LocalDate 的范围`);
    }
    return date;
  }
  if (!Array.isArray(value)) {
    throw typeMismatch(path);
  }
  if (value.length === 0) {
    return null;
  }
  const year = intToken(value[0]);
  if (year === undefined || value.length !== 3) {
    throw typeMismatch(path);
  }
  const month = intToken(value[1]);
  const day = intToken(value[2]);
  const date = year === null || month === null || day === null ? null : LocalDate.of(year, month ?? -1, day ?? -1);
  if (date === null) {
    throw new SystemError(`字段 ${path} 的日期不合法`);
  }
  return date;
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
    case 'longSet':
      // Set<Long>：null 原样；不是数组时 MismatchedInputException；成员按 Long 转换，null 与空串得到 null 成员
      // （保留，由调用方按接口处理）。去重与顺序由调用方按 HashSet 处理
      if (value === null) {
        return null;
      }
      if (!Array.isArray(value)) {
        throw typeMismatch(path);
      }
      return value.map((item, index) => coerceInteger(item, `${path}[${index}]`, LONG_MIN, LONG_MAX));
    case 'stringList':
      // List<String>：同 longSet 只接受数组，成员按 String 转换，null 成员保留
      if (value === null) {
        return null;
      }
      // StringCollectionDeserializer 将空白串按空串报 InvalidFormatException；Set<Long> 直接报字段路径。
      if (typeof value === 'string' && javaTrim(value) === '') {
        throw invalidFormat('');
      }
      if (!Array.isArray(value)) {
        throw typeMismatch(path);
      }
      return value.map((item, index) => coerceString(item, `${path}[${index}]`));
    case 'dateTime':
      return coerceDateTime(value, path);
    case 'localDate':
      return coerceLocalDate(value, path);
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
