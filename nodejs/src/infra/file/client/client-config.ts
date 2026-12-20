/**
 * 文件存储器的配置（FileClientConfig 及其子类），同 Go infra/file/clientconfig.go：配置 JSON 的 `@class`、字段顺序、
 * hutool JSONUtil.toBean 的字段转换与 Bean Validation 文案。用例来自 Java 实跑（testdata/java_probe.jsonl）。
 */
import { quoteJson, javaDoubleString } from '../../../framework/apilog/json.js';
import { invalidParam, SystemError } from '../../../framework/common/exception/service-exception.js';
import { javaDigitOf } from '../../../framework/job/java-chars.js';
import { hutoolTrim } from '../../../framework/common/util/string/string.js';
import { isParsableUrl } from '../../../framework/common/util/http/url-spec.js';
import { JavaJsonLimitError, JavaJsonSyntaxError, type JavaValue, parseJavaJson } from '../../../framework/common/util/json/json-value.js';
import { javaParseInteger } from '../../../framework/web/json/json-decode.js';
import { FileStorage } from '../../enums/index.js';

const CLASS_PREFIX = 'cn.iocoder.yudao.module.infra.framework.file.core.client.';

type FieldKind = 'string' | 'int' | 'bool';

interface ConfigClass {
  readonly storage: number;
  /** 完整类名，即配置 JSON 的 `@class`。 */
  readonly name: string;
  /** 字段按 Java 声明顺序（Jackson 输出顺序）。 */
  readonly fields: ReadonlyArray<readonly [string, FieldKind]>;
}

const CONFIG_CLASSES: readonly ConfigClass[] = [
  { storage: FileStorage.DB, name: `${CLASS_PREFIX}db.DBFileClientConfig`, fields: [['domain', 'string']] },
  {
    storage: FileStorage.LOCAL,
    name: `${CLASS_PREFIX}local.LocalFileClientConfig`,
    fields: [
      ['basePath', 'string'],
      ['domain', 'string'],
    ],
  },
  {
    storage: FileStorage.FTP,
    name: `${CLASS_PREFIX}ftp.FtpFileClientConfig`,
    fields: [
      ['basePath', 'string'],
      ['domain', 'string'],
      ['host', 'string'],
      ['port', 'int'],
      ['username', 'string'],
      ['password', 'string'],
      ['mode', 'string'],
    ],
  },
  {
    storage: FileStorage.SFTP,
    name: `${CLASS_PREFIX}sftp.SftpFileClientConfig`,
    fields: [
      ['basePath', 'string'],
      ['domain', 'string'],
      ['host', 'string'],
      ['port', 'int'],
      ['username', 'string'],
      ['password', 'string'],
    ],
  },
  {
    storage: FileStorage.S3,
    name: `${CLASS_PREFIX}s3.S3FileClientConfig`,
    fields: [
      ['endpoint', 'string'],
      ['domain', 'string'],
      ['bucket', 'string'],
      ['accessKey', 'string'],
      ['accessSecret', 'string'],
      ['enablePathStyleAccess', 'bool'],
      ['enablePublicAccess', 'bool'],
      ['region', 'string'],
    ],
  },
];

type ConfigValue = string | number | boolean | null;

/** 配置转换失败（Java 反序列化或 hutool 转换抛出的异常，按系统异常）。kind 是 Java 的异常类名。 */
export class ConfigConvertError extends SystemError {
  constructor(
    readonly kind: 'NumberFormatException' | 'IllegalArgumentException',
    message: string,
  ) {
    super(message);
  }
}

/** storage 不在 FileStorageEnum 里：Java getByStorage 返回 null 后 NPE，按系统异常。 */
export class UnknownStorageError extends SystemError {
  constructor() {
    super('未知的文件存储器');
  }
}

/** 一个文件存储器的配置（Java FileClientConfig 的某个子类）。 */
export class ClientConfig {
  private constructor(
    private readonly configClass: ConfigClass,
    private readonly values: ReadonlyMap<string, ConfigValue>,
  ) {}

  /** 配置类对应的存储器。 */
  get storage(): number {
    return this.configClass.storage;
  }

  /** String 字段：未设置时为空串。 */
  str(name: string): string {
    const value = this.values.get(name);
    return typeof value === 'string' ? value : '';
  }

  /** Integer 字段：未设置时为 null。 */
  int(name: string): number | null {
    const value = this.values.get(name);
    return typeof value === 'number' ? value : null;
  }

  /** Boolean 字段：未设置时为 null。 */
  bool(name: string): boolean | null {
    const value = this.values.get(name);
    return typeof value === 'boolean' ? value : null;
  }

  /** 按 Jackson 输出：`@class` 在前，其余字段按声明顺序，null 照常输出。 */
  toJson(): string {
    const parts = [`"@class":${quoteJson(this.configClass.name)}`];
    for (const [name] of this.configClass.fields) {
      const value = this.values.get(name) ?? null;
      parts.push(`${quoteJson(name)}:${typeof value === 'string' ? quoteJson(value) : String(value)}`);
    }
    return `{${parts.join(',')}}`;
  }

  /** 响应里的 config（FileConfigRespVO）：键顺序同 {@link toJson}。 */
  toResponse(): Record<string, string | number | boolean | null> {
    const result: Record<string, string | number | boolean | null> = { '@class': this.configClass.name };
    for (const [name] of this.configClass.fields) {
      result[name] = this.values.get(name) ?? null;
    }
    return result;
  }

  /** 按配置类转换 raw（字段按名称匹配，未知键与 `@class` 忽略，类型按 hutool 转换）。 */
  static convert(configClass: ConfigClass, raw: JavaValue): ClientConfig {
    const values = new Map<string, ConfigValue>();
    for (const [name, kind] of configClass.fields) {
      values.set(name, convertField(kind, raw.get(name)));
    }
    return new ClientConfig(configClass, values);
  }

  /**
   * ValidationUtils#validate 对配置类的校验，返回第一条违规的文案（按字段声明顺序取第一条），全部通过时为 null。
   */
  violation(): string | null {
    const notEmpty = (name: string, message: string) => (this.str(name) === '' ? message : null);
    const notNull = (name: string, message: string) => ((this.values.get(name) ?? null) === null ? message : null);
    const url = (name: string, message: string) => {
      const value = this.str(name);
      return value === '' || isParsableUrl(value) ? null : message;
    };
    let checks: Array<string | null>;
    switch (this.storage) {
      case FileStorage.DB:
        checks = [notEmpty('domain', 'domain 不能为空'), url('domain', 'domain 必须是 URL 格式')];
        break;
      case FileStorage.LOCAL:
        checks = [notEmpty('basePath', '基础路径不能为空'), notEmpty('domain', 'domain 不能为空'), url('domain', 'domain 必须是 URL 格式')];
        break;
      case FileStorage.FTP:
      case FileStorage.SFTP:
        checks = [
          notEmpty('basePath', '基础路径不能为空'),
          notEmpty('domain', 'domain 不能为空'),
          url('domain', 'domain 必须是 URL 格式'),
          notEmpty('host', 'host 不能为空'),
          notNull('port', 'port 不能为空'),
          notEmpty('username', '用户名不能为空'),
          notEmpty('password', '密码不能为空'),
        ];
        if (this.storage === FileStorage.FTP) {
          checks.push(notEmpty('mode', '连接模式不能为空'));
        }
        break;
      default:
        checks = [
          notNull('endpoint', 'endpoint 不能为空'),
          url('domain', 'domain 必须是 URL 格式'),
          notNull('bucket', 'bucket 不能为空'),
          notNull('accessKey', 'accessKey 不能为空'),
          notNull('accessSecret', 'accessSecret 不能为空'),
          notNull('enablePathStyleAccess', 'enablePathStyleAccess 不能为空'),
          notNull('enablePublicAccess', '是否公开访问不能为空'),
        ];
        // @AssertTrue isDomainValid：七牛的 endpoint 必须配置 domain
        if (this.str('endpoint').includes('qiniucs.com') && this.str('domain') === '') {
          checks.push('domain 不能为空');
        }
    }
    return checks.find((message) => message !== null) ?? null;
  }
}

function classOfStorage(storage: number): ConfigClass | null {
  return CONFIG_CLASSES.find((item) => item.storage === storage) ?? null;
}

/** hutool JSONUtil.toBean：raw 按 storage 的配置类转换，不校验。 */
export function convertClientConfig(storage: number, raw: JavaValue): ClientConfig {
  const configClass = classOfStorage(storage);
  if (configClass === null) {
    throw new UnknownStorageError();
  }
  return ClientConfig.convert(configClass, raw);
}

/**
 * FileConfigServiceImpl#parseClientConfig：请求里的 config（Map）按 storage 的配置类转换（hutool JSONUtil.toBean），
 * 再校验（违规时 400「请求参数不正确:文案」）。
 */
export function parseClientConfig(storage: number, raw: JavaValue): ClientConfig {
  const config = convertClientConfig(storage, raw);
  const message = config.violation();
  if (message !== null) {
    throw invalidParam(message);
  }
  return config;
}

/**
 * FileConfigDO.FileClientConfigTypeHandler#parse：按 `@class` 的完整类名取配置类；不认识时兼容老版本包路径，按最后一个
 * `.` 之后的类名取；都取不到时报错（读取该行的接口按系统异常）。
 */
export function parseStoredConfig(text: string): ClientConfig {
  let raw: JavaValue;
  try {
    raw = parseJavaJson(text);
  } catch (error) {
    if (error instanceof JavaJsonSyntaxError || error instanceof JavaJsonLimitError) {
      throw new ConfigConvertError('IllegalArgumentException', '文件配置 JSON 无法解析');
    }
    throw error;
  }
  if (raw.kind !== 'object') {
    throw new ConfigConvertError('IllegalArgumentException', '文件配置 JSON 不是对象');
  }
  const typeName = raw.get('@class').text ?? '';
  let configClass = CONFIG_CLASSES.find((item) => item.name === typeName) ?? null;
  if (configClass === null) {
    const index = typeName.lastIndexOf('.');
    const simple = index >= 0 ? typeName.slice(index + 1) : '';
    configClass = simple === '' ? null : (CONFIG_CLASSES.find((item) => item.name.endsWith(`.${simple}`)) ?? null);
  }
  if (configClass === null) {
    throw new ConfigConvertError('IllegalArgumentException', '文件配置缺少或不认识 FileClientConfig 类型');
  }
  return ClientConfig.convert(configClass, raw);
}

/**
 * hutool Convert（JSONUtil.toBean 的字段转换）：
 * - String：字符串原样；整数按原文（`-0` 为 `0`），小数按 Double#toString 再按 BigDecimal#toString；布尔转文本；对象、
 *   数组转紧凑 JSON；
 * - Integer：数字取 int（整数按低 32 位，小数向零截断）；布尔 1/0；字符串去空白后为空是 null，`0x` 开头按十六进制，含
 *   e/E 报错，其余先按 Integer#parseInt、再按 DecimalFormat 取开头的数字；对象、数组报错；
 * - Boolean：数字非 0 为 true；字符串去空白、转小写后在 hutool BooleanUtil 的真值表里为 true，否则 false。
 */
function convertField(kind: FieldKind, value: JavaValue): ConfigValue {
  if (value.isNull) {
    return null;
  }
  switch (kind) {
    case 'string':
      return convertString(value);
    case 'int':
      return convertInt(value);
    default:
      return convertBool(value);
  }
}

function numberFormat(): ConfigConvertError {
  // 配置可能含凭据，错误只用固定分类，不带原值
  return new ConfigConvertError('NumberFormatException', 'NumberFormatException');
}

export function convertString(value: JavaValue): string {
  switch (value.kind) {
    case 'string':
      return value.text!;
    case 'bool':
      return value.toJavaString();
    case 'int':
    case 'long':
    case 'bigint': {
      const source = value.numberSource!;
      return source === '-0' ? '0' : source;
    }
    case 'double': {
      const number = Number(value.numberSource);
      if (!Number.isFinite(number)) {
        return javaDoubleString(number);
      }
      return number === 0 ? '0.0' : bigDecimalString(javaDoubleString(number));
    }
    default:
      return value.toJson();
  }
}

/**
 * Java `new BigDecimal(text).toString()`，text 是 Double#toString 的输出：标度不小于 0 且调整指数不小于 -6 时用定点写法，
 * 否则写成 `d.dddE±n`。
 */
export function bigDecimalString(input: string): string {
  let text = input;
  let sign = '';
  if (text.startsWith('-')) {
    sign = '-';
    text = text.slice(1);
  }
  const [mantissa = '', exponentText = ''] = text.split('E');
  const exponent = exponentText === '' ? 0 : Number(exponentText);
  const [whole = '', fraction = ''] = mantissa.split('.');
  let digits = `${whole}${fraction}`.replace(/^0+/, '');
  if (digits === '') {
    digits = '0';
  }
  const scale = fraction.length - exponent;
  const adjusted = digits.length - 1 - scale;
  if (scale >= 0 && adjusted >= -6) {
    if (scale === 0) {
      return sign + digits;
    }
    if (digits.length <= scale) {
      digits = '0'.repeat(scale - digits.length + 1) + digits;
    }
    return `${sign}${digits.slice(0, digits.length - scale)}.${digits.slice(digits.length - scale)}`;
  }
  let result = digits.slice(0, 1);
  if (digits.length > 1) {
    result += `.${digits.slice(1)}`;
  }
  return adjusted >= 0 ? `${sign}${result}E+${adjusted}` : `${sign}${result}E${adjusted}`;
}

function convertInt(value: JavaValue): number | null {
  switch (value.kind) {
    case 'bool':
      return value.toJavaString() === 'true' ? 1 : 0;
    case 'int':
    case 'long':
    case 'bigint':
      return Number(BigInt.asIntN(32, BigInt(value.numberSource!)));
    case 'double':
      return javaDoubleToInt(Number(value.numberSource));
    case 'string': {
      const text = hutoolTrim(value.text!);
      if (text === '') {
        return null;
      }
      if (text.length >= 2 && text.slice(0, 2).toLowerCase() === '0x') {
        const hex = parseJavaHexInt(text.slice(2));
        if (hex === null) {
          throw numberFormat();
        }
        return hex;
      }
      if (/[eE]/.test(text)) {
        throw numberFormat();
      }
      const parsed = javaParseInteger(text, -2147483648n, 2147483647n);
      return parsed !== null ? Number(parsed) : decimalFormatInt(text);
    }
    default:
      throw numberFormat();
  }
}

/** Java `(int) double`：向零截断，越界取边界，NaN 为 0。 */
function javaDoubleToInt(value: number): number {
  if (Number.isNaN(value)) {
    return 0;
  }
  if (value >= 2147483647) {
    return 2147483647;
  }
  if (value <= -2147483648) {
    return -2147483648;
  }
  return Math.trunc(value);
}

/** Integer.parseInt(text, 16)：可带一个正负号，数字是十六进制（含全角字母数字），超出范围失败。 */
function parseJavaHexInt(input: string): number | null {
  let text = input;
  let negative = false;
  if (text.startsWith('+') || text.startsWith('-')) {
    negative = text.startsWith('-');
    text = text.slice(1);
  }
  if (text === '') {
    return null;
  }
  let value = 0;
  for (const ch of text) {
    const digit = javaHexDigit(ch);
    if (digit < 0) {
      return null;
    }
    value = value * 16 + digit;
    if (value > 2 ** 31) {
      return null;
    }
  }
  const signed = negative ? -value : value;
  return signed > 2147483647 || signed < -2147483648 ? null : signed;
}

function javaHexDigit(ch: string): number {
  const code = ch.codePointAt(0)!;
  const decimal = code <= 0xffff ? javaDigitOf(code) : -1;
  if (decimal >= 0) {
    return decimal;
  }
  if (code >= 0x61 && code <= 0x66) {
    return code - 0x61 + 10;
  }
  if (code >= 0x41 && code <= 0x46) {
    return code - 0x41 + 10;
  }
  if (code >= 0xff41 && code <= 0xff46) {
    return code - 0xff41 + 10;
  }
  if (code >= 0xff21 && code <= 0xff26) {
    return code - 0xff21 + 10;
  }
  return -1;
}

/**
 * hutool NumberUtil.parseNumber（NumberFormat.getInstance().parse）后取 intValue：可选的 `-`，数字（可夹 `,` 分组），
 * 可选的 `.` 与小数；只取开头能解析的部分，一个数字都没有时报错。整数且在 long 范围内时按 Long（低 32 位），否则按 Double。
 */
function decimalFormatInt(text: string): number {
  const chars = Array.from(text);
  let i = 0;
  let negative = false;
  if (chars[i] === '-') {
    negative = true;
    i++;
  }
  let integer = '';
  let fraction = '';
  let digits = 0;
  for (; i < chars.length; i++) {
    if (chars[i] === ',') {
      continue;
    }
    const digit = javaDigitOf(chars[i]!.codePointAt(0)!);
    if (digit < 0 || chars[i]!.length > 1) {
      break;
    }
    integer += String(digit);
    digits++;
  }
  if (chars[i] === '.') {
    for (i++; i < chars.length; i++) {
      const digit = javaDigitOf(chars[i]!.codePointAt(0)!);
      if (digit < 0 || chars[i]!.length > 1) {
        break;
      }
      fraction += String(digit);
      digits++;
    }
  }
  if (digits === 0) {
    throw numberFormat();
  }
  const whole = integer === '' ? '0' : integer;
  if (/^0*$/.test(fraction)) {
    const n = BigInt(whole);
    if (n < 2n ** 63n) {
      return Number(BigInt.asIntN(32, negative ? -n : n));
    }
  }
  const value = Number(`${whole}.${fraction}0`);
  return javaDoubleToInt(negative ? -value : value);
}

/** hutool BooleanUtil.TRUE_SET。 */
const HUTOOL_TRUE = new Set(['true', 'yes', 'y', 't', 'ok', '1', 'on', '是', '对', '真', '對', '√']);

function convertBool(value: JavaValue): boolean {
  switch (value.kind) {
    case 'bool':
      return value.toJavaString() === 'true';
    case 'int':
    case 'long':
    case 'bigint':
    case 'double':
      return Number(value.numberSource) !== 0;
    case 'string':
      return HUTOOL_TRUE.has(hutoolTrim(value.text!).toLowerCase());
    default:
      return false;
  }
}
