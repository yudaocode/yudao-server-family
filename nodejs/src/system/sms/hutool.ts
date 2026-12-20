/**
 * 短信渠道客户端用到的 Java / Hutool 语义：HashMap 遍历顺序、LinkedHashMap 去重、Hutool JSON 的读取与写出、
 * JSONObject 的取值转换（getStr、getBool、getInt、getLong、getLocalDateTime）、HttpUtil.decodeParamMap 以及若干 JDK
 * 字符串与时间解析。期望值来自 Go 同名实现所附的 Java 探针实测输出（Hutool 5.8.48、JDK 17），见 testdata/hutool-probe.txt。
 */
import { javaHashMapOrder } from '../../framework/apilog/params.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { JavaValue } from '../../framework/common/util/json/json-value.js';
import { javaDigitOf } from '../../framework/job/java-chars.js';
import { hutoolTrim, isBlank } from '../../framework/common/util/string/string.js';
import { javaUtf8 } from '../../framework/web/binding/content-disposition.js';
import { javaUrlEncode } from '../../framework/web/binding/params.js';

/** 带 Java 异常类名的错误，message 为 ExceptionUtil.getRootCauseMessage 的「类名: 消息」。 */
export class SmsJavaError extends Error {
  constructor(
    readonly javaClass: string,
    readonly javaMessage: string,
  ) {
    super(`${javaClass}: ${javaMessage}`);
    this.name = 'SmsJavaError';
  }
}

export function illegalArgument(message: string): SmsJavaError {
  return new SmsJavaError('IllegalArgumentException', message);
}

/** JDK 17 空指针的详细消息（只给出能确定的调用点）。 */
export function nullPointer(message: string): SmsJavaError {
  return new SmsJavaError('NullPointerException', message);
}

function jsonException(message: string): SmsJavaError {
  return new SmsJavaError('JSONException', message);
}

export function classCastException(from: string): SmsJavaError {
  return new SmsJavaError('ClassCastException', `class ${from} cannot be cast to class cn.hutool.json.JSONObject`);
}

/** 有序的模板参数（Java KeyValue<String, Object>），值是 Jackson 读到的 Map 成员。 */
export interface KeyValue {
  readonly key: string;
  readonly value: JavaValue;
}

// ========== HashMap / LinkedHashMap ==========

/** 重复的键保留第一次出现的位置、取最后的值。 */
function dedupe(params: readonly KeyValue[]): KeyValue[] {
  const entries: KeyValue[] = [];
  const index = new Map<string, number>();
  for (const param of params) {
    const at = index.get(param.key);
    if (at !== undefined) {
      entries[at] = { key: param.key, value: param.value };
      continue;
    }
    index.set(param.key, entries.length);
    entries.push(param);
  }
  return entries;
}

/** yudao MapUtils.convertMap 得到的 LinkedHashMap 的遍历顺序。 */
export function linkedMapEntries(params: readonly KeyValue[]): KeyValue[] {
  return dedupe(params);
}

/**
 * Hutool CollStreamUtil.toMap(list, KeyValue::getKey, KeyValue::getValue) 得到的 HashMap 的遍历顺序：重复的键在原位置
 * 换成后面的值（不模拟红黑树化，模板参数不会碰到）。
 */
export function hashMapEntries(params: readonly KeyValue[]): KeyValue[] {
  const entries = dedupe(params);
  const byKey = new Map(entries.map((entry) => [entry.key, entry]));
  return javaHashMapOrder(entries.map((entry) => entry.key)).map((key) => byKey.get(key) as KeyValue);
}

// ========== JDK 字符串与数字 ==========

/** text.split(" ").length：没有空格时为 1（含空串），否则去掉末尾的空串。 */
export function javaSplitSpaceLen(text: string): number {
  const parts = text.split(' ');
  if (parts.length === 1) {
    return 1;
  }
  while (parts.length > 0 && parts[parts.length - 1] === '') {
    parts.pop();
  }
  return parts.length;
}

/** Hutool StrUtil.subBefore(text, " ", true)。 */
export function subBeforeLastSpace(text: string): string {
  if (text === '') {
    return text;
  }
  const pos = text.lastIndexOf(' ');
  if (pos === -1) {
    return text;
  }
  return pos === 0 ? '' : text.slice(0, pos);
}

/** Hutool StrUtil.subAfter(text, " ", true)：没有空格或空格在末尾时为空串。 */
export function subAfterLastSpace(text: string): string {
  if (text === '') {
    return '';
  }
  const pos = text.lastIndexOf(' ');
  return pos === -1 || pos === text.length - 1 ? '' : text.slice(pos + 1);
}

/** 阿里云签名用的编码：表单编码后 `+`→`%20`、`*`→`%2A`、`%7E`→`~`。 */
export function percentCode(text: string): string {
  return javaUrlEncode(text).replaceAll('+', '%20').replaceAll('*', '%2A').replaceAll('%7E', '~');
}

function numberFormatError(message: string): SmsJavaError {
  return new SmsJavaError('NumberFormatException', message);
}

/** Long.valueOf / Integer.valueOf(String) 的解析与异常文案：text 为 null 对应 Java null，bits 为 32 或 64。 */
export function javaParseInteger(text: string | null | undefined, bits: 32 | 64): bigint {
  if (text === null || text === undefined) {
    throw numberFormatError('Cannot parse null string');
  }
  const fail = (): never => {
    throw numberFormatError(`For input string: "${text}"`);
  };
  if (text.length === 0) {
    fail();
  }
  let negative = false;
  let start = 0;
  if (text[0] === '-' || text[0] === '+') {
    negative = text[0] === '-';
    start = 1;
    if (text.length === 1) {
      fail();
    }
  }
  let limit = 1n << BigInt(bits - 1);
  if (!negative) {
    limit -= 1n;
  }
  let value = 0n;
  // Character.digit(char, 10)：按 UTF-16 码元，增补平面的数字不认
  for (let i = start; i < text.length; i++) {
    const digit = javaDigitOf(text.charCodeAt(i));
    if (digit < 0) {
      fail();
    }
    value = value * 10n + BigInt(digit);
    if (value > limit) {
      fail();
    }
  }
  return negative ? -value : value;
}

// ========== LocalDateTime ==========

/**
 * Java LocalDateTime：wallMs 是墙上时间按 UTC 计的毫秒数，nanoOfMilli 是不足一毫秒的纳秒。超出 JavaScript Date 范围时
 * wallMs 为 NaN（写库时报错，Java 同样写不进 datetime 列）。
 */
export class LocalDateTime {
  constructor(
    readonly wallMs: number,
    readonly nanoOfMilli: number = 0,
  ) {}

  /** 按 Java 宽松历法进位（月、日、时、分、秒、毫秒越界向后进位），年份可为 0 与负数。 */
  static of(year: number, month: number, day: number, hour = 0, minute = 0, second = 0, millis = 0, nanoOfMilli = 0): LocalDateTime {
    const date = new Date(0);
    date.setUTCFullYear(year, month - 1, day);
    date.setUTCHours(hour, minute, second, millis);
    return new LocalDateTime(date.getTime(), nanoOfMilli);
  }

  plusSeconds(seconds: number): LocalDateTime {
    return new LocalDateTime(this.wallMs + seconds * 1000, this.nanoOfMilli);
  }

  private fields(): { year: number; month: number; day: number; hour: number; minute: number; second: number; nano: number } {
    const date = new Date(this.wallMs);
    return {
      year: date.getUTCFullYear(),
      month: date.getUTCMonth() + 1,
      day: date.getUTCDate(),
      hour: date.getUTCHours(),
      minute: date.getUTCMinutes(),
      second: date.getUTCSeconds(),
      nano: date.getUTCMilliseconds() * 1_000_000 + this.nanoOfMilli,
    };
  }

  /** 写入 datetime 列的文本 `yyyy-MM-dd HH:mm:ss.ffffff`（微秒以下截断，MySQL 再按列精度舍入，同 Go 驱动）。 */
  toDbText(): string {
    if (!Number.isFinite(this.wallMs)) {
      throw new Error('时间超出可写入的范围');
    }
    const f = this.fields();
    if (f.year < 0 || f.year > 9999) {
      throw new Error(`时间的年份 ${f.year} 超出可写入的范围`);
    }
    const micros = String(Math.floor(f.nano / 1000)).padStart(6, '0');
    return `${String(f.year).padStart(4, '0')}-${pad2(f.month)}-${pad2(f.day)} ${pad2(f.hour)}:${pad2(f.minute)}:${pad2(f.second)}.${micros}`;
  }

  /** LocalDateTime#toString。 */
  toJavaString(): string {
    if (!Number.isFinite(this.wallMs)) {
      return 'Invalid';
    }
    const f = this.fields();
    let year: string;
    if (f.year < 0) {
      year = `-${String(-f.year).padStart(4, '0')}`;
    } else if (f.year > 9999) {
      year = `+${f.year}`;
    } else {
      year = String(f.year).padStart(4, '0');
    }
    let text = `${year}-${pad2(f.month)}-${pad2(f.day)}T${pad2(f.hour)}:${pad2(f.minute)}`;
    if (f.second > 0 || f.nano > 0) {
      text += `:${pad2(f.second)}`;
      if (f.nano > 0) {
        if (f.nano % 1_000_000 === 0) {
          text += `.${String(f.nano / 1_000_000).padStart(3, '0')}`;
        } else if (f.nano % 1000 === 0) {
          text += `.${String(f.nano / 1000).padStart(6, '0')}`;
        } else {
          text += `.${String(f.nano).padStart(9, '0')}`;
        }
      }
    }
    return text;
  }
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

/** 墙上时间所在的时区（服务配置的时区，同数据库读写）。 */
export interface WallClock {
  /** 时间戳在该时区的墙上时间（LocalDateTime.ofInstant）。 */
  wallOf(epochMillis: number): LocalDateTime;
  /** 当前的墙上时间。 */
  now(): LocalDateTime;
}

const ZONE_TEXT = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})$/;

/** 用 ZoneClock 的时区换算墙上时间；now 可替换（测试）。 */
export function zoneWallClock(clock: ZoneClock, now: () => number = Date.now): WallClock {
  const wallOf = (epochMillis: number): LocalDateTime => {
    const date = new Date(epochMillis);
    if (!Number.isFinite(date.getTime())) {
      return new LocalDateTime(Number.NaN);
    }
    const match = ZONE_TEXT.exec(clock.format(date));
    if (match === null) {
      return new LocalDateTime(Number.NaN);
    }
    const [y, mo, d, h, mi, s, ms] = match.slice(1).map(Number) as [number, number, number, number, number, number, number];
    return LocalDateTime.of(y, mo, d, h, mi, s, ms);
  };
  return { wallOf, now: () => wallOf(now()) };
}

// ========== java.time.Instant#parse ==========

const INSTANT_PATTERN =
  /^([+-]\d{5,10}|[+-]?\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d{0,9}))?([Zz]|[+-]\d{2}:\d{2}(?::\d{2})?)$/;

/**
 * Instant.parse(text) 之后取 UTC 的墙上时间（LocalDateTime.ofInstant(.., UTC)）。text 为 null 对应 Java null
 * （NullPointerException）。解析失败的异常消息里的下标只给出 0，Java 会给出实际出错的位置（同 Go）。
 */
export function javaParseInstantUtc(text: string | null | undefined): LocalDateTime {
  if (text === null || text === undefined) {
    throw nullPointer('text');
  }
  const fail = (): never => {
    throw new SmsJavaError('DateTimeParseException', `Text '${text}' could not be parsed at index 0`);
  };
  const match = INSTANT_PATTERN.exec(text);
  if (match === null) {
    return fail();
  }
  const year = Number(match[1]);
  if (!Number.isFinite(year) || year > 1_000_000_000 || year < -1_000_000_000) {
    return fail();
  }
  const month = Number(match[2]);
  const day = Number(match[3]);
  let hour = Number(match[4]);
  const minute = Number(match[5]);
  let second = Number(match[6]);
  const fraction = match[7] ?? '';
  const nano = fraction === '' ? 0 : Number(fraction.padEnd(9, '0'));
  if (month < 1 || month > 12 || day < 1 || minute > 59 || second > 60) {
    return fail();
  }
  // 闰秒 60 按 59 秒处理；24:00:00 是次日零点
  if (second === 60) {
    second = 59;
  }
  let extraDay = false;
  if (hour === 24) {
    if (minute !== 0 || second !== 0 || nano !== 0) {
      return fail();
    }
    hour = 0;
    extraDay = true;
  } else if (hour > 23) {
    return fail();
  }
  const checked = LocalDateTime.of(year, month, day);
  if (Number.isFinite(checked.wallMs)) {
    const date = new Date(checked.wallMs);
    if (date.getUTCDate() !== day || date.getUTCMonth() + 1 !== month) {
      return fail();
    }
  }
  let offset = 0;
  const zone = match[8] as string;
  if (zone !== 'Z' && zone !== 'z') {
    const sign = zone[0] === '-' ? -1 : 1;
    const offsetHour = Number(zone.slice(1, 3));
    const offsetMinute = Number(zone.slice(4, 6));
    const offsetSecond = zone.length === 9 ? Number(zone.slice(7, 9)) : 0;
    if (offsetHour > 18 || offsetMinute > 59 || offsetSecond > 59 || (offsetHour === 18 && (offsetMinute > 0 || offsetSecond > 0))) {
      return fail();
    }
    offset = sign * (offsetHour * 3600 + offsetMinute * 60 + offsetSecond);
  }
  const millis = Math.floor(nano / 1_000_000);
  const result = LocalDateTime.of(year, month, extraDay ? day + 1 : day, hour, minute, second, millis, nano % 1_000_000);
  return result.plusSeconds(-offset);
}

// ========== Hutool JSON ==========

export type HKind =
  /** JSONNull / null */
  | 'null'
  | 'bool'
  | 'string'
  /** Integer 或 Long：text 是十进制文本 */
  | 'int'
  /** BigDecimal：text 是 JSON 里的数字文本 */
  | 'decimal'
  /** 已按 Hutool 写出规则渲染的数字文本（来自 Java Double），只用于写出 */
  | 'raw'
  /** JSONObject（有序） */
  | 'object'
  /** JSONArray */
  | 'array';

const MAX_JSON_DEPTH = 1000;
/** 数字文本的长度上限，更长的不按 BigDecimal 处理（回调接口不需要登录，避免超长数字拖慢解析）。 */
const MAX_NUMBER_TEXT = 4096;
/** 写成不带指数的文本时允许的小数位数 / 补零个数，超出时退回 BigDecimal#toString（Java 会写出巨大的文本）。 */
const MAX_PLAIN_SCALE = 100_000;

/** BooleanUtil.TRUE_SET。 */
const HUTOOL_TRUE_SET = new Set(['true', 'yes', 'y', 't', 'ok', '1', 'on', '是', '对', '真', '對', '√']);

/** Hutool 读到的 JSON 值。对象保持键的出现顺序，重复的键保留第一次的位置、取最后的值。 */
export class HValue {
  static readonly NULL = new HValue('null');

  constructor(
    readonly kind: HKind,
    /** string、int、decimal、raw 的文本 */
    readonly text: string = '',
    readonly flag: boolean = false,
    readonly keys: readonly string[] = [],
    readonly items: readonly HValue[] = [],
  ) {}

  static string(text: string): HValue {
    return new HValue('string', text);
  }

  static bool(value: boolean): HValue {
    return new HValue('bool', '', value);
  }

  static object(keys: readonly string[], items: readonly HValue[]): HValue {
    return new HValue('object', '', false, keys, items);
  }

  static array(items: readonly HValue[]): HValue {
    return new HValue('array', '', false, [], items);
  }

  /** JSONObject#get(key)：不是对象或没有该键时为 undefined（Java null）；键存在而值为 JSON null 时为 NULL。 */
  get(key: string): HValue | undefined {
    if (this.kind !== 'object') {
      return undefined;
    }
    const index = this.keys.indexOf(key);
    return index < 0 ? undefined : this.items[index];
  }

  containsKey(key: string): boolean {
    return this.get(key) !== undefined;
  }

  /** JSONObject / JSONArray#toString。ignoreNull 为 true 时跳过 null 成员与 null 元素（toJsonStr 的默认配置）。 */
  write(ignoreNull: boolean): string {
    const out: string[] = [];
    this.writeTo(out, ignoreNull);
    return out.join('');
  }

  private writeTo(out: string[], ignoreNull: boolean): void {
    switch (this.kind) {
      case 'null':
        out.push('null');
        return;
      case 'bool':
        out.push(this.flag ? 'true' : 'false');
        return;
      case 'string':
        out.push(hutoolQuote(this.text));
        return;
      case 'int':
      case 'raw':
        out.push(this.text);
        return;
      case 'decimal': {
        const decimal = parseBigDec(this.text);
        out.push(decimal === null ? this.text : strippedPlain(decimal));
        return;
      }
      case 'object': {
        out.push('{');
        let first = true;
        this.keys.forEach((key, index) => {
          const item = this.items[index] as HValue;
          if (ignoreNull && item.kind === 'null') {
            return;
          }
          if (!first) {
            out.push(',');
          }
          first = false;
          out.push(hutoolQuote(key), ':');
          item.writeTo(out, ignoreNull);
        });
        out.push('}');
        return;
      }
      case 'array': {
        out.push('[');
        let first = true;
        for (const item of this.items) {
          if (ignoreNull && item.kind === 'null') {
            continue;
          }
          if (!first) {
            out.push(',');
          }
          first = false;
          item.writeTo(out, ignoreNull);
        }
        out.push(']');
        return;
      }
    }
  }

  /** JSONObject#getStr / Convert.toStr：null 为 null，对象与数组是 Hutool 的 JSON 文本（保留 null 成员）。 */
  str(): string | null {
    switch (this.kind) {
      case 'null':
        return null;
      case 'bool':
        return this.flag ? 'true' : 'false';
      case 'string':
      case 'int':
      case 'raw':
        return this.text;
      case 'decimal': {
        const decimal = parseBigDec(this.text);
        return decimal === null ? this.text : bigDecString(decimal);
      }
      default:
        return this.write(false);
    }
  }

  /** 对象里某个键的 getStr，缺少键为 null。 */
  strOf(key: string): string | null {
    return this.get(key)?.str() ?? null;
  }

  /**
   * Convert.toBool(value, null)：null 为 null；数字不为 0 即真；其余按文本（去空白、转小写）是否在 TRUE_SET 内，不在时为
   * 假（不是 null）。
   */
  boolean(): boolean | null {
    switch (this.kind) {
      case 'null':
        return null;
      case 'bool':
        return this.flag;
      case 'int':
        return this.text !== '0';
      case 'decimal':
        return Number(this.text) !== 0;
      default:
        return HUTOOL_TRUE_SET.has(hutoolTrim(this.str() as string).toLowerCase());
    }
  }

  /** JSONObject#getLong：无法转换为 null；数字取 longValue，布尔为 1 或 0，文本见 stringToInteger。 */
  long(): bigint | null {
    let value: bigint | null;
    switch (this.kind) {
      case 'bool':
        value = this.flag ? 1n : 0n;
        break;
      case 'int':
        value = BigInt(this.text);
        break;
      case 'decimal': {
        const decimal = parseBigDec(this.text);
        if (decimal === null) {
          return null;
        }
        value = truncated(decimal);
        break;
      }
      case 'string':
        value = stringToInteger(this.text);
        break;
      default:
        return null;
    }
    return value === null ? null : BigInt.asIntN(64, value);
  }

  /** JSONObject#getInt：同 long，再取低 32 位。 */
  integer(): number | null {
    const value = this.long();
    return value === null ? null : Number(BigInt.asIntN(32, value));
  }

  /** JSONObject#getLocalDateTime(key, null)：数字按毫秒时间戳，文本按 hutoolParseDate；无法转换为 null。 */
  localDateTime(clock: WallClock): LocalDateTime | null {
    switch (this.kind) {
      case 'int':
      case 'decimal': {
        const millis = this.long();
        return millis === null ? null : clock.wallOf(Number(millis));
      }
      case 'string':
      case 'bool':
        return hutoolParseDate(this.str() as string, clock);
      default:
        return null;
    }
  }

  /**
   * JSONObject#getJSONObject(key) 与 JSONArray#getJSONObject(i) 对值的转换：null 为 null，对象原样，文本按 JSON 对象解析，
   * 数字与布尔是空对象，数组抛 ClassCastException。
   */
  object(): HValue | null {
    switch (this.kind) {
      case 'null':
        return null;
      case 'object':
        return this;
      case 'string':
        return hutoolParseJson(this.text, false);
      case 'array':
        throw classCastException('cn.hutool.json.JSONArray');
      default:
        return HValue.object([], []);
    }
  }

  /**
   * JSONObject#getJSONArray(key) 对值的转换：null 为 null，数组原样，文本按 JSON 数组解析，对象抛 ClassCastException，
   * 数字与布尔抛 JSONException。
   */
  array(): HValue | null {
    switch (this.kind) {
      case 'null':
        return null;
      case 'array':
        return this;
      case 'string':
        return hutoolParseJson(this.text, true);
      case 'object':
        throw new SmsJavaError(
          'ClassCastException',
          'class cn.hutool.json.JSONObject cannot be cast to class cn.hutool.json.JSONArray',
        );
      default:
        throw jsonException('JSONArray initial value should be a string or collection or array.');
    }
  }

  /** JSONArray#getJSONObject(i)：越界与 null 元素都是 null。 */
  objectAt(index: number): HValue | null {
    if (this.kind !== 'array' || index < 0 || index >= this.items.length) {
      return null;
    }
    return (this.items[index] as HValue).object();
  }

  /** JSONObject#getJSONObject(key)：缺少键与 null 为 null。 */
  objectOf(key: string): HValue | null {
    const item = this.get(key);
    return item === undefined ? null : item.object();
  }

  /** JSONObject#getJSONArray(key)：缺少键与 null 为 null。 */
  arrayOf(key: string): HValue | null {
    const item = this.get(key);
    return item === undefined ? null : item.array();
  }

  /** 值在 Hutool 里的 Java 类名（只用于异常消息）。 */
  javaClassName(): string {
    switch (this.kind) {
      case 'null':
        return 'cn.hutool.json.JSONNull';
      case 'bool':
        return 'java.lang.Boolean';
      case 'string':
        return 'java.lang.String';
      case 'int':
        return 'java.lang.Integer';
      case 'decimal':
        return 'java.math.BigDecimal';
      case 'array':
        return 'cn.hutool.json.JSONArray';
      default:
        return 'cn.hutool.json.JSONObject';
    }
  }
}

/**
 * JSONUtil.parseObj(text)（asArray 为 false）或 JSONUtil.parseArray(text)。解析对象时保留 null 成员；解析数组时丢弃 null
 * 成员与 null 元素（Hutool 此时按忽略 null 创建）。只接受标准 JSON：Hutool 另外容忍单引号、无引号的键、尾逗号、XML 等，
 * 这里一律按解析失败处理。文本后面多余的内容与 Hutool 一样被忽略。
 */
export function hutoolParseJson(text: string, asArray: boolean): HValue {
  const trimmed = hutoolTrim(text);
  const want = asArray ? '[' : '{';
  if (trimmed === '' || trimmed[0] !== want) {
    throw jsonException(asArray ? "A JSONArray text must start with '['" : "A JSONObject text must begin with '{'");
  }
  try {
    return new JsonReader(trimmed, asArray).value(0);
  } catch (error) {
    if (error instanceof JsonSyntax) {
      throw jsonException('JSON 格式不正确');
    }
    throw error;
  }
}

class JsonSyntax extends Error {}

/** 标准 JSON 的递归下降解析（只读第一个值）。 */
class JsonReader {
  private pos = 0;

  constructor(
    private readonly text: string,
    private readonly dropNull: boolean,
  ) {}

  private fail(): never {
    throw new JsonSyntax();
  }

  private skipSpace(): void {
    while (this.pos < this.text.length) {
      const code = this.text.charCodeAt(this.pos);
      if (code !== 0x20 && code !== 0x09 && code !== 0x0a && code !== 0x0d) {
        return;
      }
      this.pos++;
    }
  }

  private literal(word: string): void {
    if (!this.text.startsWith(word, this.pos)) {
      this.fail();
    }
    this.pos += word.length;
  }

  value(depth: number): HValue {
    this.skipSpace();
    const char = this.text[this.pos];
    switch (char) {
      case '{':
        if (depth + 1 > MAX_JSON_DEPTH) {
          this.fail();
        }
        return this.object(depth + 1);
      case '[':
        if (depth + 1 > MAX_JSON_DEPTH) {
          this.fail();
        }
        return this.array(depth + 1);
      case '"':
        return HValue.string(this.string());
      case 't':
        this.literal('true');
        return HValue.bool(true);
      case 'f':
        this.literal('false');
        return HValue.bool(false);
      case 'n':
        this.literal('null');
        return HValue.NULL;
      default:
        return classifyNumber(this.number());
    }
  }

  private object(depth: number): HValue {
    this.pos++;
    const keys: string[] = [];
    const items: HValue[] = [];
    const index = new Map<string, number>();
    this.skipSpace();
    if (this.text[this.pos] === '}') {
      this.pos++;
      return HValue.object(keys, items);
    }
    for (;;) {
      this.skipSpace();
      if (this.text[this.pos] !== '"') {
        this.fail();
      }
      const key = this.string();
      this.skipSpace();
      if (this.text[this.pos] !== ':') {
        this.fail();
      }
      this.pos++;
      const item = this.value(depth);
      const at = index.get(key);
      if (at === undefined) {
        index.set(key, keys.length);
        keys.push(key);
        items.push(item);
      } else {
        items[at] = item;
      }
      this.skipSpace();
      const next = this.text[this.pos];
      this.pos++;
      if (next === '}') {
        break;
      }
      if (next !== ',') {
        this.fail();
      }
    }
    if (!this.dropNull) {
      return HValue.object(keys, items);
    }
    const keptKeys: string[] = [];
    const keptItems: HValue[] = [];
    items.forEach((item, i) => {
      if (item.kind !== 'null') {
        keptKeys.push(keys[i] as string);
        keptItems.push(item);
      }
    });
    return HValue.object(keptKeys, keptItems);
  }

  private array(depth: number): HValue {
    this.pos++;
    const items: HValue[] = [];
    this.skipSpace();
    if (this.text[this.pos] === ']') {
      this.pos++;
      return HValue.array(items);
    }
    for (;;) {
      const item = this.value(depth);
      if (!(this.dropNull && item.kind === 'null')) {
        items.push(item);
      }
      this.skipSpace();
      const next = this.text[this.pos];
      this.pos++;
      if (next === ']') {
        return HValue.array(items);
      }
      if (next !== ',') {
        this.fail();
      }
    }
  }

  private hex4(): number {
    const digits = this.text.slice(this.pos, this.pos + 4);
    if (!/^[0-9a-fA-F]{4}$/.test(digits)) {
      this.fail();
    }
    this.pos += 4;
    return Number.parseInt(digits, 16);
  }

  /** 字符串字面量；落单的代理项换成 U+FFFD（同 Go encoding/json）。 */
  private string(): string {
    this.pos++;
    let out = '';
    for (;;) {
      if (this.pos >= this.text.length) {
        this.fail();
      }
      const code = this.text.charCodeAt(this.pos);
      if (code === 0x22) {
        this.pos++;
        return out;
      }
      if (code < 0x20) {
        this.fail();
      }
      if (code !== 0x5c) {
        out += this.text[this.pos];
        this.pos++;
        continue;
      }
      const escape = this.text[this.pos + 1];
      this.pos += 2;
      switch (escape) {
        case '"':
        case '\\':
        case '/':
          out += escape;
          break;
        case 'b':
          out += '\b';
          break;
        case 'f':
          out += '\f';
          break;
        case 'n':
          out += '\n';
          break;
        case 'r':
          out += '\r';
          break;
        case 't':
          out += '\t';
          break;
        case 'u': {
          const unit = this.hex4();
          if (unit >= 0xd800 && unit <= 0xdbff && this.text.startsWith('\\u', this.pos)) {
            const save = this.pos;
            this.pos += 2;
            const low = this.hex4();
            if (low >= 0xdc00 && low <= 0xdfff) {
              out += String.fromCharCode(unit, low);
              break;
            }
            this.pos = save;
          }
          out += unit >= 0xd800 && unit <= 0xdfff ? '\uFFFD' : String.fromCharCode(unit);
          break;
        }
        default:
          this.fail();
      }
    }
  }

  private number(): string {
    const match = /-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/y;
    match.lastIndex = this.pos;
    const found = match.exec(this.text);
    if (found === null || found[0] === '' || found[0] === '-') {
      this.fail();
    }
    this.pos += found[0].length;
    return found[0];
  }
}

const LONG_MIN = -(2n ** 63n);
const LONG_MAX = 2n ** 63n - 1n;

/**
 * Hutool JSONTokener 对数字的归类：没有小数点与指数的按 Integer、Long；超出 Long 与 `-0` 是字符串；其余是 BigDecimal。
 */
function classifyNumber(text: string): HValue {
  if (!/[.eE]/.test(text)) {
    if (text === '-0') {
      return HValue.string(text);
    }
    const value = BigInt(text);
    return value >= LONG_MIN && value <= LONG_MAX ? new HValue('int', value.toString()) : HValue.string(text);
  }
  return new HValue('decimal', text);
}

// ========== BigDecimal ==========

/** java.math.BigDecimal：unscaled × 10^-scale。 */
interface BigDec {
  readonly unscaled: bigint;
  readonly scale: number;
}

const DECIMAL_PATTERN = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/;

function parseBigDec(text: string): BigDec | null {
  if (text.length > MAX_NUMBER_TEXT) {
    return null;
  }
  const match = DECIMAL_PATTERN.exec(text);
  if (match === null) {
    return null;
  }
  const fraction = match[3] ?? '';
  let unscaled = BigInt((match[2] as string) + fraction);
  if (match[1] === '-') {
    unscaled = -unscaled;
  }
  let scale = fraction.length;
  if (match[4] !== undefined) {
    const exponent = Number(match[4]);
    if (!Number.isSafeInteger(exponent) || exponent > 2147483647 || exponent < -2147483647) {
      return null;
    }
    scale -= exponent;
  }
  return { unscaled, scale };
}

function absText(value: bigint): string {
  return (value < 0n ? -value : value).toString();
}

/** BigDecimal#toString。 */
function bigDecString(decimal: BigDec): string {
  const digits = absText(decimal.unscaled);
  const sign = decimal.unscaled < 0n ? '-' : '';
  if (decimal.scale === 0) {
    return sign + digits;
  }
  const adjusted = -decimal.scale + (digits.length - 1);
  if (decimal.scale > 0 && adjusted >= -6) {
    const pad = decimal.scale - digits.length;
    if (pad >= 0) {
      return `${sign}0.${'0'.repeat(pad)}${digits}`;
    }
    return `${sign}${digits.slice(0, digits.length - decimal.scale)}.${digits.slice(digits.length - decimal.scale)}`;
  }
  let text = digits.slice(0, 1);
  if (digits.length > 1) {
    text += `.${digits.slice(1)}`;
  }
  text += 'E';
  if (adjusted >= 0) {
    text += '+';
  }
  return sign + text + String(adjusted);
}

/** NumberUtil.toStr(BigDecimal, true)：stripTrailingZeros().toPlainString()。 */
function strippedPlain(decimal: BigDec): string {
  if (decimal.unscaled === 0n) {
    return '0';
  }
  const sign = decimal.unscaled < 0n ? '-' : '';
  const all = absText(decimal.unscaled);
  const digits = all.replace(/0+$/, '');
  const scale = decimal.scale - (all.length - digits.length);
  if (scale > MAX_PLAIN_SCALE || -scale > MAX_PLAIN_SCALE) {
    return bigDecString(decimal);
  }
  if (scale <= 0) {
    return sign + digits + '0'.repeat(-scale);
  }
  if (scale >= digits.length) {
    return `${sign}0.${'0'.repeat(scale - digits.length)}${digits}`;
  }
  return `${sign}${digits.slice(0, digits.length - scale)}.${digits.slice(digits.length - scale)}`;
}

/** Number#longValue 之前的整数部分：小数向零取整。 */
function truncated(decimal: BigDec): bigint {
  if (decimal.scale > 0) {
    if (decimal.scale > 5000) {
      return 0n;
    }
    return decimal.unscaled / 10n ** BigInt(decimal.scale);
  }
  if (decimal.scale < 0) {
    // 乘以 10^k，k 不小于 64 时低 64 位恒为 0
    if (-decimal.scale >= 64) {
      return 0n;
    }
    return decimal.unscaled * 10n ** BigInt(-decimal.scale);
  }
  return decimal.unscaled;
}

/**
 * NumberUtil.parseInt / parseLong 的常见路径：去空白后取开头的数字（可带正负号与小数部分，小数向零取整），后面的内容忽略；
 * 以 0x 开头按十六进制；没有数字为 null。Hutool 另外接受千分位逗号、指数等写法，这里不支持（同 Go）。
 */
function stringToInteger(text: string): bigint | null {
  const trimmed = hutoolTrim(text);
  if (trimmed === '' || trimmed.length > MAX_NUMBER_TEXT) {
    return null;
  }
  let negative = false;
  let body = trimmed;
  if (body[0] === '-' || body[0] === '+') {
    negative = body[0] === '-';
    body = body.slice(1);
  }
  if (body.length > 2 && body[0] === '0' && (body[1] === 'x' || body[1] === 'X')) {
    const hex = body.slice(2);
    if (!/^[0-9a-fA-F]+$/.test(hex)) {
      return null;
    }
    const value = BigInt(`0x${hex}`);
    return negative ? -value : value;
  }
  const digits = /^[0-9]*/.exec(body)?.[0] ?? '';
  if (digits === '') {
    return null;
  }
  const value = BigInt(digits);
  return negative ? -value : value;
}

// ========== Hutool JSON 写出 ==========

/**
 * JSONUtil.quote：只转义 `"`、`\`、\b \t \n \f \r，以及 U+0000–U+001F、U+0080–U+00A0、U+2000–U+2010、U+2028–U+202F、
 * U+2066–U+206F（\u 加小写十六进制）；`/` 与 U+007F 不转义，增补平面的字符原样。
 */
export function hutoolQuote(text: string): string {
  let out = '"';
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    const char = text[i] as string;
    if (char === '\\' || char === '"') {
      out += `\\${char}`;
    } else if (code === 0x08) {
      out += '\\b';
    } else if (code === 0x09) {
      out += '\\t';
    } else if (code === 0x0a) {
      out += '\\n';
    } else if (code === 0x0c) {
      out += '\\f';
    } else if (code === 0x0d) {
      out += '\\r';
    } else if (
      code < 0x20 ||
      (code >= 0x80 && code <= 0xa0) ||
      (code >= 0x2000 && code <= 0x2010) ||
      (code >= 0x2028 && code <= 0x202f) ||
      (code >= 0x2066 && code <= 0x206f)
    ) {
      out += `\\u${code.toString(16).padStart(4, '0')}`;
    } else {
      out += char;
    }
  }
  return `${out}"`;
}

/**
 * 把 Jackson 读到的 Object（JavaValue）换成 Hutool 写出时的值：Double 按 NumberUtil.toStr 去掉末尾的 0，非有限值在
 * Hutool 里抛 JSONException。
 */
export function fromJavaValue(value: JavaValue): HValue {
  switch (value.kind) {
    case 'null':
      return HValue.NULL;
    case 'bool':
      return HValue.bool(value.toJavaString() === 'true');
    case 'string':
      return HValue.string(value.toJavaString());
    case 'int':
    case 'long':
    case 'bigint':
      return new HValue('int', value.toJavaString());
    case 'double': {
      let text = value.toJavaString();
      if (!Number.isFinite(Number(text))) {
        throw jsonException('JSON does not allow non-finite numbers.');
      }
      if (text.includes('.') && !/[eE]/.test(text)) {
        text = text.replace(/0+$/, '');
        if (text.endsWith('.')) {
          text = text.slice(0, -1);
        }
      }
      return new HValue('raw', text);
    }
    case 'object': {
      const keys = value.keys();
      return HValue.object(
        keys,
        keys.map((key) => fromJavaValue(value.get(key))),
      );
    }
    case 'array': {
      const items: HValue[] = [];
      for (let i = 0; i < value.size; i++) {
        items.push(fromJavaValue(value.at(i)));
      }
      return HValue.array(items);
    }
  }
}

// ========== Hutool Convert.toLocalDateTime ==========

const HUTOOL_TIME_PATTERN = /^\d{1,2}:\d{1,2}(:\d{1,2})?$/;
const HUTOOL_NORM_PATTERN = /^\d{4}-\d{1,2}-\d{1,2}([\t\n\f\r ]\d{1,2}:\d{1,2}(:\d{1,2})?(.\d{1,6})?)?$/;
const HUTOOL_ISO_PATTERN = /^(\d{4})-(\d{1,2})-(\d{1,2})T(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.(\d{1,6}))?/;
const HUTOOL_NORM_PARTS = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[\t\n\f\r ](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:.(\d{1,6}))?)?/;

function atoiLoose(text: string | undefined): number {
  return text !== undefined && /^[+-]?\d+$/.test(text) ? Number(text) : 0;
}

/**
 * DateUtil.parse(CharSequence) 再取系统时区的墙上时间。字符串里的时区偏移与 `Z` 被忽略，只取墙上时间（实测 Hutool 如此）；
 * 月、日、时等越界时与 Java 的宽松历法一样向后进位。支持：纯数字（yyyyMMddHHmmss、yyyyMMddHHmmssSSS、yyyyMMdd、HHmmss、
 * 13 位毫秒时间戳）、HH:mm(:ss)、带 T 的 ISO 形式、yyyy-MM-dd[ HH:mm[:ss[.SSS]]] 及其 `/` `.` 年月日时分秒写法；RFC 2822
 * 等其它写法按无法解析处理（Java 会解析，同 Go）。
 */
export function hutoolParseDate(input: string, clock: WallClock): LocalDateTime | null {
  const text = hutoolTrim(input).replaceAll('日', '').replaceAll('秒', '');
  if (text === '') {
    return null;
  }
  if (/^[0-9]+$/.test(text)) {
    const n = (from: number, to: number): number => Number(text.slice(from, to));
    switch (text.length) {
      case 14:
        return LocalDateTime.of(n(0, 4), n(4, 6), n(6, 8), n(8, 10), n(10, 12), n(12, 14));
      case 17:
        return LocalDateTime.of(n(0, 4), n(4, 6), n(6, 8), n(8, 10), n(10, 12), n(12, 14), n(14, 17));
      case 8:
        return LocalDateTime.of(n(0, 4), n(4, 6), n(6, 8));
      case 6:
        return LocalDateTime.of(1970, 1, 1, n(0, 2), n(2, 4), n(4, 6));
      case 13:
        return clock.wallOf(Number(text));
      default:
        return null;
    }
  }
  if (HUTOOL_TIME_PATTERN.test(text)) {
    const parts = text.split(':');
    const today = new Date(clock.now().wallMs);
    return LocalDateTime.of(
      today.getUTCFullYear(),
      today.getUTCMonth() + 1,
      today.getUTCDate(),
      atoiLoose(parts[0]),
      atoiLoose(parts[1]),
      parts.length === 3 ? atoiLoose(parts[2]) : 0,
    );
  }
  if (text.includes('T')) {
    const match = HUTOOL_ISO_PATTERN.exec(text);
    if (match === null) {
      return null;
    }
    // 毫秒位按数值读取，位数多时进位（".123456Z" 是 123456 毫秒）
    return LocalDateTime.of(
      atoiLoose(match[1]),
      atoiLoose(match[2]),
      atoiLoose(match[3]),
      atoiLoose(match[4]),
      atoiLoose(match[5]),
      atoiLoose(match[6]),
      atoiLoose(match[7]),
    );
  }
  // normalize：日期与时间只能各一段
  const fields = text
    .split(' ')
    .map((field) => hutoolTrim(field))
    .filter((field) => field !== '');
  if (fields.length < 1 || fields.length > 2) {
    return null;
  }
  let normalized = (fields[0] as string).replace(/[/.年月]/g, '-');
  if (fields.length === 2) {
    let timePart = (fields[1] as string).replace(/[时分秒]/g, ':');
    if (timePart.endsWith(':')) {
      timePart = timePart.slice(0, -1);
    }
    normalized += ` ${timePart.replaceAll(',', '.')}`;
  }
  if (!HUTOOL_NORM_PATTERN.test(normalized)) {
    return null;
  }
  const match = HUTOOL_NORM_PARTS.exec(normalized);
  if (match === null) {
    return null;
  }
  let millis = 0;
  const dot = normalized.indexOf('.');
  if (dot > 0 && normalized.split(':').length - 1 === 2) {
    millis = atoiLoose(normalized.slice(dot + 1, dot + 4));
  }
  return LocalDateTime.of(
    atoiLoose(match[1]),
    atoiLoose(match[2]),
    atoiLoose(match[3]),
    atoiLoose(match[4]),
    atoiLoose(match[5]),
    atoiLoose(match[6]),
    millis,
  );
}

// ========== HttpUtil.decodeParamMap ==========

function unhex(byte: number): number {
  if (byte >= 0x30 && byte <= 0x39) {
    return byte - 0x30;
  }
  if (byte >= 0x61 && byte <= 0x66) {
    return byte - 0x61 + 10;
  }
  if (byte >= 0x41 && byte <= 0x46) {
    return byte - 0x41 + 10;
  }
  return -1;
}

/**
 * Hutool URLDecoder.decode(text, UTF_8, false)：只解 %XX，`+` 不变，非法序列保持原样；解出的字节按 new String(bytes, UTF_8)
 * 解码（不完整的多字节序列换成 U+FFFD）。
 */
function percentDecode(text: string): string {
  if (!text.includes('%')) {
    return text;
  }
  const source = Buffer.from(text, 'utf8');
  const data: number[] = [];
  for (let i = 0; i < source.length; i++) {
    const byte = source[i] as number;
    if (byte === 0x25 && i + 2 < source.length) {
      const high = unhex(source[i + 1] as number);
      const low = unhex(source[i + 2] as number);
      if (high >= 0 && low >= 0) {
        data.push((high << 4) | low);
        i += 2;
        continue;
      }
    }
    data.push(byte);
  }
  return javaUtf8(Uint8Array.from(data));
}

/**
 * HttpUtil.decodeParamMap(text, UTF_8)：不把 `+` 当空格，百分号序列非法时原样保留；带 `?` 时只取其后的部分，纯 URL 为空；
 * `&amp;` 当作 `&`；没有 `=` 的片段值为 null；键重复时后者覆盖。
 */
export function hutoolDecodeParamMap(input: string): Map<string, string | null> {
  const result = new Map<string, string | null>();
  if (isBlank(input)) {
    return result;
  }
  let text = input;
  const question = text.indexOf('?');
  if (question > -1) {
    text = text.slice(question + 1);
    if (isBlank(text)) {
      return result;
    }
  } else if (text.startsWith('http://') || text.startsWith('https://')) {
    return result;
  }
  const add = (name: string | null, value: string): void => {
    if (name !== null) {
      result.set(percentDecode(name), percentDecode(value));
    } else {
      result.set(percentDecode(value), null);
    }
  };
  let name: string | null = null;
  let pos = 0;
  let i = 0;
  for (; i < text.length; i++) {
    const char = text[i];
    if (char === '=') {
      if (name === null) {
        name = text.slice(pos, i);
        pos = i + 1;
      }
    } else if (char === '&') {
      add(name, text.slice(pos, i));
      name = null;
      if (i + 4 < text.length && text.slice(i + 1, i + 5) === 'amp;') {
        i += 4;
      }
      pos = i + 1;
    }
  }
  add(name, text.slice(pos, i));
  return result;
}
