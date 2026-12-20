/**
 * 请求参数的类型转换，对应 Spring 6.2 的 `@RequestParam` 转换与查询对象（`@ModelAttribute`）的数据绑定。
 * 文案与 Go `framework/web` 的 params.go、binder.go 相同（Spring 6.2.19 实跑过的部分见该处注释）：
 *
 * - `@RequestParam` 转换失败（MethodArgumentTypeMismatchException）：
 *   「请求参数类型错误:Method parameter '名称': Failed to convert value of type '来源' to required type '目标'; 原因」；
 * - 查询对象字段转换失败（BindException）：「请求参数不正确:Failed to convert property value of type … for property '名称'; …」，
 *   多个字段失败时按参数名排序取第一个（ServletRequestParameterPropertyValues 用 TreeMap），之后才看 @Valid 校验。
 */
import { invalidParam, missingParam, SystemError, typeMismatch } from '../../common/exception/service-exception.js';
import { hasText, javaTrim, trimAllWhitespace } from '../../common/util/string/string.js';
import { LocalDate } from '../../common/util/date/local-date.js';
import { javaParseInteger } from '../json/json-decode.js';
import type { PageParam } from '../../common/pojo/page-param.js';

/**
 * 参数来源：`all` 带 `name[]` 回退（Spring resolveName），`raw` 只取同名参数（查询串在前、表单体在后），`names` 为全部参数名
 * （可重复）。
 */
export interface ParamSource {
  all(name: string): string[];
  raw(name: string): string[];
  names(): readonly string[];
}

const INTEGER_MIN = -2147483648n;
const INTEGER_MAX = 2147483647n;
const LONG_MIN = -9223372036854775808n;
const LONG_MAX = 9223372036854775807n;

const HEX_PREFIXES = ['0x', '0X', '#'];

/**
 * Spring NumberUtils#parseNumber 的整数部分：`0x`/`0X`/`#` 前缀（可带 `-`）按 Long.decode / Integer.decode 的十六进制，
 * 其余按 Long.valueOf / Integer.valueOf（可带 `+`、`-`，BMP 内的 Unicode 十进制数字都算）。不合法或越界时为 null。
 */
export function parseSpringInteger(text: string, min: bigint, max: bigint): bigint | null {
  const negative = text.startsWith('-');
  const body = negative ? text.slice(1) : text;
  for (const prefix of HEX_PREFIXES) {
    if (body.startsWith(prefix)) {
      const digits = body.slice(prefix.length);
      if (!/^[0-9a-fA-F]+$/.test(digits)) {
        return null;
      }
      const value = BigInt(`0x${digits}`) * (negative ? -1n : 1n);
      return value < min || value > max ? null : value;
    }
  }
  return javaParseInteger(text, min, max);
}

/** NumberUtils#parseNumber 失败时 NumberFormatException 的消息（Long.decode、Long.valueOf 的文案）。 */
export function springNumberError(text: string): string {
  const negative = text.startsWith('-');
  const body = negative ? text.slice(1) : text;
  for (const prefix of HEX_PREFIXES) {
    if (body.startsWith(prefix)) {
      const digits = body.slice(prefix.length);
      if (digits.startsWith('-') || digits.startsWith('+')) {
        return 'Sign character in wrong position';
      }
      return `For input string: "${negative ? '-' : ''}${digits}" under radix 16`;
    }
  }
  return `For input string: "${text}"`;
}

/** MethodArgumentTypeMismatchException 的文案。 */
function paramMismatch(name: string, sourceType: string, requiredType: string, detail: string): Error {
  return typeMismatch(
    `Method parameter '${name}': Failed to convert value of type '${sourceType}' to required type '${requiredType}'; ${detail}`,
  );
}

/** 查询对象字段类型不匹配（BindException）。 */
function propertyMismatch(property: string, javaType: string, value: string): Error {
  return invalidParam(
    `Failed to convert property value of type 'java.lang.String' to required type '${javaType}' for property '${property}'; For input string: "${value}"`,
  );
}

function sourceTypeOf(values: readonly string[]): string {
  return values.length > 1 ? 'java.lang.String[]' : 'java.lang.String';
}

/**
 * `@RequestParam(required = false) Long name`：去掉全部空白后为空得到 null；多个值时取第一个，第一个转换失败时
 * Spring 回退为用 `,` 连接后整体转换，文案按连接后的值。
 */
export function optionalLong(source: ParamSource, name: string): bigint | null {
  return convertNumber(source.all(name), name, 'java.lang.Long', LONG_MIN, LONG_MAX);
}

/** `@RequestParam("name") Long name`：缺参或去空白后为空时报「请求参数缺失:name」。 */
export function requiredLong(source: ParamSource, name: string): bigint {
  const value = optionalLong(source, name);
  if (value === null) {
    throw missingParam(name);
  }
  return value;
}

/** `@RequestParam("name") Integer name`。 */
export function requiredInt(source: ParamSource, name: string): number {
  const value = convertNumber(source.all(name), name, 'java.lang.Integer', INTEGER_MIN, INTEGER_MAX);
  if (value === null) {
    throw missingParam(name);
  }
  return Number(value);
}

/** `@RequestParam(required = false) Integer name`。 */
export function optionalInt(source: ParamSource, name: string): number | null {
  const value = convertNumber(source.all(name), name, 'java.lang.Integer', INTEGER_MIN, INTEGER_MAX);
  return value === null ? null : Number(value);
}

function convertNumber(values: readonly string[], name: string, javaType: string, min: bigint, max: bigint): bigint | null {
  const first = values[0];
  if (first === undefined) {
    return null;
  }
  const trimmed = trimAllWhitespace(first);
  if (trimmed === '') {
    return null;
  }
  const value = parseSpringInteger(trimmed, min, max);
  if (value !== null) {
    return value;
  }
  const failed = values.length === 1 ? trimmed : trimAllWhitespace(values.join(','));
  throw paramMismatch(name, sourceTypeOf(values), javaType, springNumberError(failed));
}

/**
 * `@RequestParam List<Long>` 的转换结果。Spring 把去空白后为空的段转成 null 成员，各接口在 Java 里对 null 成员的结果
 * 不同（条件匹配不到行、校验时报不存在、写库或缓存键为 null 时系统异常），由调用方按接口处理。
 */
export class LongList {
  constructor(
    /** 非 null 成员，保持原顺序。 */
    readonly values: readonly bigint[],
    /** 第一个 null 成员之前的非 null 成员个数；没有 null 成员时为 -1。 */
    readonly nullAt: number,
  ) {}

  get hasNull(): boolean {
    return this.nullAt >= 0;
  }

  /** 空集合（单个值且为空串，如 `ids=`）。 */
  get empty(): boolean {
    return this.values.length === 0 && this.nullAt < 0;
  }

  /** 第一个 null 成员之前的非 null 成员（Java 按顺序逐个校验、遇到 null 之前会校验的部分）。 */
  get beforeNull(): readonly bigint[] {
    return this.nullAt < 0 ? this.values : this.values.slice(0, this.nullAt);
  }
}

/**
 * `@RequestParam("ids") List<Long> ids`：单个值按 `,` 拆分，多个值逐个转换；各段去掉全部空白后为空时是 null 成员。
 * 单个值为空串（`ids=`）时是空集合（StringUtils.commaDelimitedListToStringArray 对空串返回零个成员）。
 * 转换失败的文案：单个值报整个值（去掉全部空白），多个值报失败的那一个。
 */
export function requiredLongList(source: ParamSource, name: string): LongList {
  const values = source.all(name);
  if (values.length === 0) {
    throw missingParam(name);
  }
  const single = values.length === 1;
  const parts = single ? (values[0] === '' ? [] : (values[0] ?? '').split(',')) : values;
  const result: bigint[] = [];
  let nullAt = -1;
  for (const part of parts) {
    const trimmed = trimAllWhitespace(part);
    if (trimmed === '') {
      if (nullAt < 0) {
        nullAt = result.length;
      }
      continue;
    }
    const value = parseSpringInteger(trimmed, LONG_MIN, LONG_MAX);
    if (value === null) {
      const failed = trimAllWhitespace(single ? (values[0] ?? '') : part);
      throw paramMismatch(name, sourceTypeOf(values), 'java.util.List', springNumberError(failed));
    }
    result.push(value);
  }
  return new LongList(result, nullAt);
}

/**
 * `@RequestParam("name") List<String> name`：单个值按 `,` 拆分后各段按 String#trim 去掉首尾空白，空串得到空集合；
 * 多个值逐个原样保留。
 */
export function requiredStringList(source: ParamSource, name: string): string[] {
  const values = source.all(name);
  if (values.length === 0) {
    throw missingParam(name);
  }
  if (values.length > 1) {
    return values;
  }
  const value = values[0] ?? '';
  return value === '' ? [] : value.split(',').map((part) => javaTrim(part));
}

/** Spring StringToBooleanConverter：去空白后为空得到 null；true/on/yes/1 与 false/off/no/0（不区分大小写）。 */
function springBool(raw: string): boolean | null | undefined {
  switch (raw.trim().toLowerCase()) {
    case '':
      return null;
    case 'true':
    case 'on':
    case 'yes':
    case '1':
      return true;
    case 'false':
    case 'off':
    case 'no':
    case '0':
      return false;
    default:
      return undefined;
  }
}

/** `@RequestParam(required = false) Boolean name`。 */
export function optionalBool(source: ParamSource, name: string): boolean | null {
  const values = source.all(name);
  const first = values[0];
  if (first === undefined) {
    return null;
  }
  const value = springBool(first);
  if (value === undefined) {
    throw paramMismatch(name, sourceTypeOf(values), 'java.lang.Boolean', `Invalid boolean value [${values.join(',')}]`);
  }
  return value;
}

/**
 * 代码生成 pageReqVO.vm 给每个字段加的注解（9be291b8 的模板：`@Schema(description = …)`）。Spring 的类型转换错误把字段注解
 * 写进目标类型（TypeDescriptor#toString），生成物的 LocalDate、LocalDateTime 标量字段据此报错，见 {@link QueryBinder#localDate}。
 */
export const PAGE_REQ_VO_ANNOTATIONS: readonly string[] = ['io.swagger.v3.oas.annotations.media.Schema'];

const DATE_TIME_FORMAT = 'org.springframework.format.annotation.DateTimeFormat';

/** 时间字段只带 `@DateTimeFormat`（探针 VO）：下标写法转换失败时目标类型只写这一个注解。 */
export const DATE_TIME_FORMAT_ONLY: readonly string[] = [DATE_TIME_FORMAT];

/**
 * 时间字段先 `@Schema` 后 `@DateTimeFormat`（pageReqVO.vm 的 BETWEEN 字段，及 UserPageReqVO 等手写 VO）：Spring 按字段上声明的
 * 顺序写出注解（TypeDescriptor#toString），各 VO 的顺序见 e2e/support/fixtures/hand_datetime_java_probe.tsv。
 */
export const SCHEMA_THEN_DATE_TIME_FORMAT: readonly string[] = [PAGE_REQ_VO_ANNOTATIONS[0] ?? '', DATE_TIME_FORMAT];

/** 时间字段先 `@DateTimeFormat` 后 `@Schema`（DictTypePageReqVO、TenantPageReqVO、JobLogPageReqVO 等）。 */
export const DATE_TIME_FORMAT_THEN_SCHEMA: readonly string[] = [DATE_TIME_FORMAT, PAGE_REQ_VO_ANNOTATIONS[0] ?? ''];

/** `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：两端都可能为空，值为本地时间文本。 */
export type TimeRange = readonly [string | null, string | null];

/**
 * `LocalDate[]` 字段（同样 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，代码生成的 DATE 列范围查询）：两端都可能为空，
 * 值为 `yyyy-MM-dd`（时分秒丢弃）。
 */
export type DateRange = readonly [string | null, string | null];

/** Spring DataBinder 的 autoGrowCollectionLimit：下标写法的数组最多扩到 256 项。 */
const AUTO_GROW_COLLECTION_LIMIT = 256;

/** 带 `@DateTimeFormat` 的时间数组的元素类型：Java 类名与单个值的转换（没有文本为 null，不合法为 undefined）。 */
export interface TemporalType {
  readonly javaType: string;
  convert(text: string): string | null | undefined;
}

/**
 * 整个时间数组赋值（`name` 或 `name[]`）有一项转换失败：Spring 6.2.19 实测，单个值回显整个原值，多个值回显第一个值，
 * 目标元素类型不带注解。
 */
function timeArrayMismatch(name: string, sourceType: string, shown: string, type: TemporalType): Error {
  return invalidParam(
    `Failed to convert property value of type '${sourceType}' to required type '${type.javaType}[]' for property '${name}'; ` +
      `Failed to convert from type [java.lang.String] to type [${type.javaType}] for value [${shown}]`,
  );
}

/**
 * `name[下标]` 一项（或单个时间字段）转换失败：属性名带原样下标，回显第一个值（不去空白），目标类型按字段上声明的顺序带注解
 * （annotations 为注解全名）。
 */
function timeElementMismatch(key: string, sourceType: string, shown: string, type: TemporalType, annotations: readonly string[]): Error {
  return invalidParam(
    `Failed to convert property value of type '${sourceType}' to required type '${type.javaType}' for property '${key}'; ` +
      `Failed to convert from type [java.lang.String] to type [${[...annotations.map((annotation) => `@${annotation}`), type.javaType].join(' ')}] for value [${shown}]`,
  );
}

/**
 * FormattingConversionService 的 ParserConverter：没有文本（StringUtils#hasText）为 null，否则按 `@DateTimeFormat` 解析
 * （不去首尾空白）。不合法时为 undefined。
 */
function convertDateTime(text: string): string | null | undefined {
  if (!hasText(text)) {
    return null;
  }
  return parseLocalDateTime(text) ?? undefined;
}

const DATE_TIME = /^(\d{4})-(\d{2})-(\d{2})([ Tt])(\d{2}):(\d{2})(?::(\d{2})(\.\d{0,9})?)?$/;

/**
 * `yyyy-MM-dd HH:mm:ss`（Spring 换成 `uuuu` 并用 STRICT 解析）或回退的 ISO `LocalDateTime.parse`
 * （`ISO_LOCAL_DATE_TIME`：`T` 不区分大小写，`HH:mm[:ss[.f]]`，小数点后可以没有数字）；返回可直接用于比较 datetime 列的
 * 本地时间文本（库里按服务端时区存本地时间），不合法时为 null。年份只认 0000～9999 的四位数（Spring 实测 ISO 写法还接受
 * `+12024`、负数年份，见 AGENTS.md 第 13 节）。
 */
export function parseLocalDateTime(text: string): string | null {
  const match = DATE_TIME.exec(text);
  if (match === null) {
    return null;
  }
  const [, year, month, day, separator, hour, minute, second, fraction] = match;
  if (separator === ' ' && (second === undefined || fraction !== undefined)) {
    return null;
  }
  // Date.UTC 会把 0～99 年映射到 1900 年代，用 setUTCFullYear 按公历（含 0 年）校验
  const date = new Date(0);
  date.setUTCFullYear(Number(year), Number(month) - 1, Number(day));
  date.setUTCHours(Number(hour), Number(minute), Number(second ?? 0), 0);
  if (
    date.getUTCFullYear() !== Number(year) ||
    date.getUTCMonth() !== Number(month) - 1 ||
    date.getUTCDate() !== Number(day) ||
    date.getUTCHours() !== Number(hour) ||
    date.getUTCMinutes() !== Number(minute) ||
    date.getUTCSeconds() !== Number(second ?? 0)
  ) {
    return null;
  }
  const nanos = fraction === undefined || fraction === '.' ? '' : fraction;
  return `${year}-${month}-${day} ${hour}:${minute}:${second ?? '00'}${nanos}`;
}

/**
 * `LocalDate` 按 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`：整段符合模式（STRICT）时取日期部分，否则回退 ISO
 * `LocalDate.parse`（只认 `yyyy-MM-dd`，带 `T` 的写法不接受）；返回 `yyyy-MM-dd`，不合法时为 null。Spring 6.2.19 实跑见
 * `output/family-six-system-infra.PUzvG2/nodejs/codegen-localdate/result.tsv`（QUERY 行）。年份只认四位（同 parseLocalDateTime）。
 */
export function parseLocalDate(text: string): string | null {
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(text)) {
    return parseLocalDateTime(text)?.slice(0, 10) ?? null;
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    return LocalDate.parse(text)?.toString() ?? null;
  }
  return null;
}

const LOCAL_DATE_TIME: TemporalType = { javaType: 'java.time.LocalDateTime', convert: convertDateTime };
const LOCAL_DATE: TemporalType = {
  javaType: 'java.time.LocalDate',
  convert: (text) => (hasText(text) ? (parseLocalDate(text) ?? undefined) : null),
};

/**
 * AbstractNestablePropertyAccessor#getPropertyNameKeyEnd：从 start 起找与前面 `[` 配对的 `]`（中间成对的 `[`、`]` 跳过），
 * 没有时为 -1。
 */
function propertyKeyEnd(key: string, start: number): number {
  let unclosed = 0;
  for (let i = start; i < key.length; i++) {
    const c = key[i];
    if (c === '[') {
      unclosed++;
    } else if (c === ']') {
      if (unclosed === 0) {
        return i;
      }
      unclosed--;
    }
  }
  return -1;
}

/**
 * PropertyAccessorUtils#getFirstNestedPropertySeparatorIndex：整个参数名里第一个不在下标内的 `.`；遇到 `[` 或 `]` 都翻转
 * 「在下标内」（不配对，`name[0]].x` 的 `.` 算在下标内）。
 */
function hasNestedSeparator(key: string): boolean {
  let inKey = false;
  for (const c of key) {
    if (c === '[' || c === ']') {
      inKey = !inKey;
    } else if (c === '.' && !inKey) {
      return true;
    }
  }
  return false;
}

/**
 * 下标写法的参数名是否是嵌套路径：有下标外的 `.`，或第一个下标之后又有一个配对的 `[…]`（getPropertyNameTokens 的下一个键）。
 * 其余字符被 Spring 忽略（`name[0]x`、`name[0]]`、`name[0]].x` 等同 `name[0]`）。
 */
function isNestedKey(key: string, firstKeyEnd: number): boolean {
  if (hasNestedSeparator(key)) {
    return true;
  }
  const rest = key.slice(firstKeyEnd + 1);
  for (let i = 0; i < rest.length; i++) {
    if (rest[i] === '[' && propertyKeyEnd(rest, i + 1) >= 0) {
      return true;
    }
  }
  return false;
}

/**
 * 字段取值的来源与绑定错误的先后（Spring 6.2.19 WebDataBinder#doBind 依次 checkFieldDefaults、checkFieldMarkers、
 * adaptEmptyArrayIndices，各自把字段追加到最后）：按参数名排序的位置（NAMED）、`!name`（DEFAULTED）、`_name`（MARKED，
 * 空值不会转换失败）、`name[]`（ADAPTED）。
 */
const NAMED = -1;
const DEFAULTED = 0;
const MARKED = 1;
const ADAPTED = 2;

/**
 * 查询对象的数据绑定：先逐个做类型转换并收集错误，再按登记顺序做 @Valid 校验。`done()` 抛出第一个错误。
 */
export class QueryBinder {
  private readonly errors = new Map<string, Error>();
  /**
   * WebDataBinder#doBind 追加到最后的属性（checkFieldDefaults 的 `!name`，其后 adaptEmptyArrayIndices 的 `name[]`）的绑定
   * 错误：排在全部按名字排序的错误之后，先按追加的批次、再按名字。
   */
  private readonly lateErrors = new Map<string, { rank: number; error: Error }>();
  private readonly checks: Array<() => void> = [];

  constructor(private readonly source: ParamSource) {}

  private record(name: string, error: unknown, rank: number = NAMED): void {
    const err = error instanceof Error ? error : new Error(String(error));
    if (rank === NAMED) {
      if (!this.errors.has(name)) {
        this.errors.set(name, err);
      }
    } else if (!this.lateErrors.has(name)) {
      this.lateErrors.set(name, { rank, error: err });
    }
  }

  /**
   * 字段的取值与来源（WebDataBinder#doBind，三步都只在还没有精确名字 `name` 时追加）：有 `name` 时取它；否则
   * checkFieldDefaults 把 `!name` 的值作为 `name` 追加在最后；仍没有时 checkFieldMarkers 因 `_name` 追加空值（values 为空、
   * rank 为 MARKED）；都没有时 adaptEmptyArrayIndices 把 `name[]` 改名为 `name` 追加在最后。前一步追加后，后面的写法被丢弃。
   */
  private field(name: string): { values: string[]; rank: number } {
    const plain = this.source.raw(name);
    if (plain.length > 0) {
      return { values: plain, rank: NAMED };
    }
    const defaulted = this.source.raw(`!${name}`);
    if (defaulted.length > 0) {
      return { values: defaulted, rank: DEFAULTED };
    }
    if (this.source.raw(`_${name}`).length > 0) {
      return { values: [], rank: MARKED };
    }
    return { values: this.source.raw(`${name}[]`), rank: ADAPTED };
  }

  /** WebDataBinder#checkFieldMarkers：字段取 `_name` 的空值（Boolean 为 false，数组为空数组，其余为 null）。 */
  private marked(name: string): boolean {
    return this.field(name).rank === MARKED;
  }

  /** String 字段：不存在为 null；多个值用 `,` 连接；空串原样保留。 */
  string(name: string): string | null {
    const values = this.field(name).values;
    return values.length === 0 ? null : values.join(',');
  }

  private number(name: string, javaType: string, min: bigint, max: bigint): bigint | null {
    const { values, rank } = this.field(name);
    const first = values[0];
    if (first === undefined) {
      return null;
    }
    const trimmed = trimAllWhitespace(first);
    if (trimmed === '') {
      return null;
    }
    const value = parseSpringInteger(trimmed, min, max);
    if (value === null) {
      this.record(name, propertyMismatch(name, javaType, trimmed), rank);
    }
    return value;
  }

  /** Integer 字段。 */
  int(name: string): number | null {
    const value = this.number(name, 'java.lang.Integer', INTEGER_MIN, INTEGER_MAX);
    return value === null ? null : Number(value);
  }

  /** Long 字段。 */
  long(name: string): bigint | null {
    return this.number(name, 'java.lang.Long', LONG_MIN, LONG_MAX);
  }

  /** Boolean 字段。 */
  bool(name: string): boolean | null {
    const { values, rank } = this.field(name);
    const first = values[0];
    if (first === undefined) {
      // WebDataBinder#getEmptyValue：Boolean 字段的空值是 FALSE
      return this.marked(name) ? false : null;
    }
    // 先经 ConversionService（多个值取第一个，StringToBooleanConverter 去空白）；失败时回退 CustomBooleanEditor，
    // 文案回显原值（多个值逗号连接，不去空白），见 time-range-spring-probe-r9.tsv
    const value = springBool(first);
    if (value === undefined) {
      this.record(
        name,
        invalidParam(
          `Failed to convert property value of type '${sourceTypeOf(values)}' to required type 'java.lang.Boolean' for property '${name}'; ` +
            `Invalid boolean value [${values.join(',')}]`,
        ),
        rank,
      );
      return null;
    }
    return value;
  }

  /**
   * 单个 `LocalDateTime` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，同 Go `PropTime`）：多个值取第一个
   * （ArrayToObjectConverter）；没有文本时为 null（ParserConverter 按 StringUtils#hasText）；有文本时不去首尾空白，格式不对
   * 时回退 ISO，仍失败时报类型错误（单值的源类型为 String，多值为 String[]）。返回本地时间文本。annotations 为字段上的注解，
   * 按声明顺序写进错误文案（见 {@link SCHEMA_THEN_DATE_TIME_FORMAT}）。
   */
  time(name: string, annotations: readonly string[] = DATE_TIME_FORMAT_ONLY): string | null {
    const { values, rank } = this.field(name);
    const first = values[0];
    if (first === undefined) {
      return null;
    }
    const value = convertDateTime(first);
    if (value === undefined) {
      this.record(name, timeElementMismatch(name, sourceTypeOf(values), first, LOCAL_DATE_TIME, annotations), rank);
      return null;
    }
    return value;
  }

  /**
   * 单个不带注解的 `LocalDate` 字段（代码生成 pageReqVO.vm 非 BETWEEN 条件的 DATE 列）：Spring 默认的 LocalDate 格式化
   * （SHORT 风格，失败回退 ISO `LocalDate.parse`）只按 ISO 实现，即只认 `yyyy-MM-dd`，带空格或 `T` 的日期时间都是类型错误；
   * 多个值取第一个；没有文本为 null；不去首尾空白；`name[下标]` 写法因属性不是数组抛 InvalidPropertyException（系统异常）。
   * 返回 `yyyy-MM-dd`。Spring 6.2.19 实跑见 testdata/date-query-java-probe.tsv（EQ 行）。
   *
   * annotations 为字段上的注解（全名）：类型错误文案的「to type [...]」按 Spring TypeDescriptor#toString 在类型前写出各注解。
   * 真实生成的 pageReqVO 每个字段都带 `@Schema`，生成物传 {@link PAGE_REQ_VO_ANNOTATIONS}；上面的探针 VO 不带注解。
   */
  localDate(name: string, annotations: readonly string[] = []): string | null {
    return this.isoScalar(name, 'java.time.LocalDate', annotations, (text) =>
      /^\d{4}-\d{2}-\d{2}$/.test(text) ? (LocalDate.parse(text)?.toString() ?? null) : null,
    );
  }

  /**
   * 单个不带注解的 `LocalDateTime` 字段（代码生成 pageReqVO.vm 非 BETWEEN 条件的 datetime 列）：同 {@link localDate}，只按 ISO
   * `LocalDateTime.parse`（`ISO_LOCAL_DATE_TIME`：`T` 不区分大小写，`HH:mm[:ss[.f]]`，小数点后 0～9 位），带空格的写法、只有日期、
   * 带偏移或时区的都是类型错误。返回可直接比较 datetime 列的本地时间文本（同 {@link parseLocalDateTime}）。Spring 6.2.19 实跑见
   * testdata/datetime-query-java-probe.tsv。annotations 同 {@link localDate}。
   */
  localDateTime(name: string, annotations: readonly string[] = []): string | null {
    return this.isoScalar(name, 'java.time.LocalDateTime', annotations, (text) => (/^[^ ]*$/.test(text) ? parseLocalDateTime(text) : null));
  }

  /**
   * 不带注解的单个 java.time 字段：Spring 默认格式化（SHORT 风格，随 Accept-Language）失败后回退 ISO 解析，这里只实现 ISO。
   * 多个值取第一个（ArrayToObjectConverter）；没有文本为 null；不去首尾空白；`name[下标]` 因属性不是数组抛
   * InvalidPropertyException（系统异常，不是绑定错误）。
   */
  private isoScalar(name: string, javaType: string, annotations: readonly string[], parse: (text: string) => string | null): string | null {
    const prefix = `${name}[`;
    for (const key of new Set(this.source.names())) {
      if (key.startsWith(prefix) && key !== `${name}[]` && propertyKeyEnd(key, prefix.length) >= 0) {
        throw new SystemError(
          `InvalidPropertyException: Invalid property '${key}': Property referenced in indexed property path '${key}' is neither an array nor a List nor a Map`,
        );
      }
    }
    const { values, rank } = this.field(name);
    const first = values[0];
    if (first === undefined || !hasText(first)) {
      return null;
    }
    const value = parse(first);
    if (value === null) {
      this.record(
        name,
        invalidParam(
          `Failed to convert property value of type '${sourceTypeOf(values)}' to required type '${javaType}' for property '${name}'; ` +
            `Failed to convert from type [java.lang.String] to type [${[...annotations.map((annotation) => `@${annotation}`), javaType].join(' ')}] for value [${first}]`,
        ),
        rank,
      );
    }
    return value;
  }

  /**
   * `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：Mapper 的 betweenIfPresent 只用前两项。
   * annotations 为字段上的注解（按声明顺序），用于下标写法的错误文案。
   */
  timeRange(name: string, annotations: readonly string[] = DATE_TIME_FORMAT_ONLY): TimeRange {
    const values = this.timeValues(name, LOCAL_DATE_TIME, annotations);
    return [values[0] ?? null, values[1] ?? null];
  }

  /**
   * `LocalDate[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，代码生成的 DATE 列）：数组的绑定规则同
   * {@link timeValues}，元素按 {@link parseLocalDate} 转换，错误文案的类型为 `java.time.LocalDate`；只用前两项。
   */
  dateRange(name: string, annotations: readonly string[] = DATE_TIME_FORMAT_ONLY): DateRange {
    const values = this.timeValues(name, LOCAL_DATE, annotations);
    return [values[0] ?? null, values[1] ?? null];
  }

  /**
   * `LocalDateTime[]` 字段绑定后的完整数组（没有赋值为空数组），按 Spring 6.2.19 ServletRequestDataBinder：
   *
   * - 参数按名字排序依次赋值：先 `name` 整体赋值，再逐个 `name[下标]`（Vue3 qs 写法，按需加长数组；同一下标多个值取第一个，
   *   不去空白）；没有 `name` 时按 {@link field} 的顺序取 `!name`、`_name`（空数组）或 `name[]` 作为 `name` 追加在最后，
   *   在下标写法之后整体赋值（`_name=1&name[0]=…` 得到空数组）；
   * - 任一项转换失败按参数错误记下（同一属性只记第一条，多个属性取参数名最小的，追加在最后的排在最后、`!` 批次先于 `[]`
   *   批次），该次赋值不生效；下标写法的属性名按 Spring 规范化（去掉下标两侧成对的引号）；
   * - 下标取到与 `[` 配对的 `]` 为止，之后的字符忽略（`name[0]x`、`name[0]].x` 等同 `name[0]`）；整个参数名里有下标外的
   *   `.`（遇 `[`、`]` 翻转是否在下标内）或第一个下标之后又一个下标时是嵌套路径，LocalDateTime 无法自动创建，抛
   *   NullValueInNestedPathException；
   * - 下标按 Integer#parseInt 解析（可带符号、前导零），失败抛 NumberFormatException；下标为负时转换前取旧值即越界，
   *   不小于 256（autoGrowCollectionLimit）而数组不够长时在该项转换成功后 Array.set 越界，都抛 InvalidPropertyException。
   *   三者都不是绑定错误，按系统异常。
   *
   * 逐条结果与 Spring 实跑一致的用例见 testdata 下的 time-range-spring-probe.tsv、time-range-spring-probe-extra.tsv 与
   * time-range-spring-probe-r9.tsv。
   */
  timeValues(name: string, type: TemporalType = LOCAL_DATE_TIME, annotations: readonly string[] = DATE_TIME_FORMAT_ONLY): Array<string | null> {
    const plain = this.source.raw(name);
    let array = plain.length > 0 ? this.timeArray(name, plain, NAMED, type) : null;
    const prefix = `${name}[`;
    const keys = [...new Set(this.source.names())].filter((key) => key.startsWith(prefix) && key !== `${name}[]`).sort();
    for (const key of keys) {
      const end = propertyKeyEnd(key, prefix.length);
      if (end < 0) {
        // 没有配对的 `]`：整个参数名不是该字段的属性路径，忽略
        continue;
      }
      if (isNestedKey(key, end)) {
        throw new SystemError(
          `NullValueInNestedPathException: Invalid property '${name}': Could not instantiate property type [${type.javaType}] to auto-grow nested property path`,
        );
      }
      let text = key.slice(prefix.length, end);
      // PropertyTokenHolder 去掉成对的单引号或双引号
      if (text.length >= 2 && text[0] === text[text.length - 1] && (text[0] === "'" || text[0] === '"')) {
        text = text.slice(1, -1);
      }
      const parsedIndex = javaParseInteger(text, INTEGER_MIN, INTEGER_MAX);
      if (parsedIndex === null) {
        throw new SystemError(`NumberFormatException: For input string: "${text}"`);
      }
      const index = Number(parsedIndex);
      if (index < 0) {
        // BeanPropertyBindingResult 开启 extractOldValueForEditor：转换前先 Array.get(数组, 下标) 取旧值，负下标在这里越界，
        // 值不合法也不会走到转换（Java 9be291b8 双库实跑 `createTime[-1]=bad` 为系统异常）
        throw new SystemError(`InvalidPropertyException: Invalid array index in property path '${key}'`);
      }
      const values = this.source.raw(key);
      const first = values[0] ?? '';
      const value = type.convert(first);
      if (value === undefined) {
        this.record(key, timeElementMismatch(`${name}[${text}]`, sourceTypeOf(values), first, type, annotations));
        continue;
      }
      array ??= [];
      if (index >= array.length && index < AUTO_GROW_COLLECTION_LIMIT) {
        while (array.length <= index) {
          array.push(null);
        }
      }
      if (index < 0 || index >= array.length) {
        throw new SystemError(`InvalidPropertyException: Invalid array index in property path '${key}'`);
      }
      array[index] = value;
    }
    if (plain.length === 0) {
      // 追加在最后的 `name`（`!name`、`_name` 的空数组或 `name[]`）在下标写法之后整体赋值
      const { values, rank } = this.field(name);
      if (rank === MARKED) {
        array = [];
      } else if (values.length > 0) {
        array = this.timeArray(name, values, rank, type) ?? array;
      }
    }
    return array ?? [];
  }

  /**
   * 整个数组赋值：单个值经 StringToArrayConverter 按 `,` 拆开、各段 String#trim（空串为零项）；多个值经
   * ArrayToArrayConverter 逐个转换、不去空白。失败时记一条参数错误并返回 null（字段不赋值）。
   */
  private timeArray(name: string, values: readonly string[], rank: number, type: TemporalType): Array<string | null> | null {
    const single = values.length === 1;
    const raw = values[0] ?? '';
    const parts = single ? (raw === '' ? [] : raw.split(',').map((part) => javaTrim(part))) : values;
    const result: Array<string | null> = [];
    for (const part of parts) {
      const value = type.convert(part);
      if (value === undefined) {
        this.record(name, timeArrayMismatch(name, sourceTypeOf(values), raw, type), rank);
        return null;
      }
      result.push(value);
    }
    return result;
  }

  private pageField(name: string): { value: number | null; present: boolean } {
    const present = this.field(name).values.length > 0;
    return { value: this.int(name), present };
  }

  /**
   * 继承的 PageParam：缺省 1/10；validate 为 true（接口参数带 @Valid/@Validated）时登记校验：传了空串按 null 触发
   * @NotNull，最小值 1，pageSize 最大 200。不校验时显式空值保留为 null（分页时按系统异常）。
   */
  page(validate: boolean): PageParam {
    const errorsBefore = new Set(this.errors.keys());
    const no = this.pageField('pageNo');
    const size = this.pageField('pageSize');
    const noFailed = this.errors.has('pageNo') && !errorsBefore.has('pageNo');
    const sizeFailed = this.errors.has('pageSize') && !errorsBefore.has('pageSize');
    const page: PageParam = {
      pageNo: no.value ?? (no.present && !noFailed ? null : 1),
      pageSize: size.value ?? (size.present && !sizeFailed ? null : 10),
    };
    if (validate) {
      this.validate(() => {
        checkPageField(page.pageNo, '页码不能为空', '页码最小值为 1', null, null);
        checkPageField(page.pageSize, '每页条数不能为空', '每页条数最小值为 1', 200, '每页条数最大值为 200');
      });
    }
    return page;
  }

  /** 登记一条校验，在全部转换成功后按登记顺序执行。 */
  validate(check: () => void): void {
    this.checks.push(check);
  }

  /** 第一个绑定错误（按参数名排序；追加在最后的 `name[]`、`!name` 排在最后，先按批次再按名字）；没有时执行校验。 */
  done(): void {
    if (this.errors.size > 0) {
      const names = [...this.errors.keys()].sort();
      throw this.errors.get(names[0] ?? '') ?? new Error('绑定错误');
    }
    const late = [...this.lateErrors.entries()].sort(([a, x], [b, y]) => x.rank - y.rank || (a < b ? -1 : a > b ? 1 : 0));
    if (late.length > 0) {
      throw late[0]?.[1].error ?? new Error('绑定错误');
    }
    for (const check of this.checks) {
      check();
    }
  }
}

function checkPageField(value: number | null, notNull: string, min: string, maxValue: number | null, max: string | null): void {
  if (value === null) {
    throw invalidParam(notNull);
  }
  if (value < 1) {
    throw invalidParam(min);
  }
  if (maxValue !== null && max !== null && value > maxValue) {
    throw invalidParam(max);
  }
}

/** @Size(max) / @Length(max) 的查询字段：null 通过，按 UTF-16 长度比较。 */
export function checkMaxLength(value: string | null, limit: number, message: string): void {
  if (value !== null && value.length > limit) {
    throw invalidParam(message);
  }
}
