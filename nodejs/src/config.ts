/**
 * 启动配置：只读环境变量，变量名与 Go、Rust 实现一致（YUDAO_*）。非法取值启动失败。
 */
import type { SenderConfig } from './framework/mq/push.js';
import { type CaptchaType, parseCaptchaType } from './framework/captcha/captcha-engine.js';
import { DEFAULT_ENCRYPTOR_PASSWORD, Encryptor } from './framework/db/encryptor.js';
import { ZoneClock } from './framework/db/zone-clock.js';
import { LOG_LEVELS, type LogLevel } from './framework/config/logger.js';
import { validateSmsCodeRange } from './system/sms/code/sms-code.config.js';

export interface AppConfig {
  readonly databaseUrl: string;
  readonly databaseMaxOpenConns: number;
  readonly jobCluster: boolean;
  readonly redisUrl: string;
  readonly host: string;
  readonly port: number;
  readonly timeZone: string;
  readonly captchaEnable: boolean;
  readonly captchaType: CaptchaType;
  readonly captchaWaterMark: string;
  readonly logLevel: LogLevel;
  /** yudao.access-log.enable：只管 API 访问日志，错误日志总是记录。 */
  readonly accessLogEnable: boolean;
  readonly openAPIEnable: boolean;
  readonly websocketSender: SenderConfig;
  readonly sseSender: SenderConfig;
  readonly websocket: WebSocketConfig;
  readonly sse: SseConfig;
  /** mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认同 Java）：加密字段的 AES 密钥。 */
  readonly encryptor: Encryptor;
  /** 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE：社交平台的服务端请求改发到这个本机地址；默认空串。 */
  readonly socialApiBaseOverride: string;
  /**
   * yudao.sms-code.*：只有验证码范围可配置（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END，默认 100000、999999），其余用 Java
   * 默认值。
   */
  readonly smsCode: SmsCodeRange;
}

export interface SmsCodeRange {
  readonly beginCode: number;
  readonly endCode: number;
}

/** yudao.websocket.*：路径固定 /infra/ws。 */
export interface WebSocketConfig {
  readonly enable: boolean;
  /** 复核会话凭据的间隔（Node 才有，Java 只在握手时校验）。 */
  readonly credentialCheckIntervalMs: number;
}

/** yudao.sse.*：路径固定 /infra/sse。 */
export interface SseConfig {
  readonly enable: boolean;
  readonly heartbeatIntervalMs: number;
  readonly emitterTimeoutMs: number;
  readonly retryIntervalMs: number;
  readonly sendTimeoutMs: number;
  readonly maxSendFailures: number;
}

const DURATION_UNITS: Readonly<Record<string, number>> = { ms: 1, s: 1000, m: 60_000, h: 3_600_000 };

/** 时长：毫秒整数，或 Go 写法的 `25s`、`500ms`、`1m30s`（单位 ms、s、m、h）；至少 1 毫秒。 */
function parseDuration(name: string, raw: string): number {
  let total: number;
  if (/^\d+$/.test(raw)) {
    total = Number(raw);
  } else if (/^(\d+(ms|s|m|h))+$/.test(raw)) {
    total = 0;
    for (const match of raw.matchAll(/(\d+)(ms|s|m|h)/g)) {
      total += Number(match[1]) * (DURATION_UNITS[match[2] ?? ''] ?? 0);
    }
  } else {
    throw new Error(`${name} 应为毫秒整数或 25s、500ms、1m30s 这样的时长：${raw}`);
  }
  if (!Number.isSafeInteger(total) || total < 1 || total > 2_147_483_647) {
    throw new Error(`${name} 必须在 1 毫秒到 2147483647 毫秒之间：${raw}`);
  }
  return total;
}

function parsePositiveInt(name: string, raw: string): number {
  if (!/^\d+$/.test(raw) || Number(raw) < 1 || Number(raw) > 2_147_483_647) {
    throw new Error(`${name} 必须是正整数：${raw}`);
  }
  return Number(raw);
}

type Env = Readonly<Record<string, string | undefined>>;

function value(env: Env, name: string, fallback: string): string {
  const raw = env[name];
  return raw === undefined || raw === '' ? fallback : raw;
}

/** Spring StringToBooleanConverter：去掉首尾空白、不区分大小写，true/on/yes/1 与 false/off/no/0。 */
function parseBoolean(name: string, raw: string): boolean {
  const text = raw.trim().toLowerCase();
  if (['true', 'on', 'yes', '1'].includes(text)) {
    return true;
  }
  if (['false', 'off', 'no', '0'].includes(text)) {
    return false;
  }
  throw new Error(`${name} 只能是 true/false、on/off、yes/no、1/0：${raw}`);
}

/** `主机:端口`，IPv6 写成 `[::1]:48080`；端口 0 表示随机端口。 */
function parseAddr(raw: string): { host: string; port: number } {
  const match = /^(?:\[([^\]]+)\]|([^:]+)):(\d{1,5})$/.exec(raw);
  const port = match ? Number(match[3]) : NaN;
  if (!match || port > 65535) {
    throw new Error(`YUDAO_SERVER_ADDR 格式应为 主机:端口：${raw}`);
  }
  return { host: match[1] ?? match[2] ?? '', port };
}

/**
 * 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE：只接受 http://127.0.0.1:端口（不带路径、查询串与账号），社交平台请求里带着
 * 社交客户端的密钥与授权码，不能借此转发到其它主机。
 */
export function parseSocialApiBaseOverride(raw: string): string {
  if (raw === '') {
    return '';
  }
  const match = /^http:\/\/127\.0\.0\.1:(\d{1,5})\/?$/i.exec(raw);
  const port = match ? Number(match[1]) : NaN;
  if (!match || port < 1 || port > 65535) {
    throw new Error('YUDAO_SOCIAL_API_BASE_OVERRIDE 只能是 http://127.0.0.1:端口（仅供测试）');
  }
  return `http://127.0.0.1:${port}`;
}

export function loadConfig(env: Env = process.env): AppConfig {
  const databaseUrl = env.YUDAO_DATABASE_URL;
  if (databaseUrl === undefined || databaseUrl === '') {
    throw new Error('缺少 YUDAO_DATABASE_URL（mysql://、mariadb://、postgres:// 或 sqlserver://用户:密码@主机:端口/库名）');
  }
  const maxOpen = Number(value(env, 'YUDAO_DATABASE_MAX_OPEN_CONNS', '20'));
  if (!Number.isInteger(maxOpen) || maxOpen <= 0) {
    throw new Error('YUDAO_DATABASE_MAX_OPEN_CONNS 必须是正整数');
  }
  const timeZone = value(env, 'YUDAO_TIME_ZONE', 'Asia/Shanghai');
  if (!ZoneClock.isValidZone(timeZone)) {
    throw new Error(`YUDAO_TIME_ZONE 不是有效的 IANA 时区：${timeZone}`);
  }
  const captchaTypeRaw = value(env, 'YUDAO_CAPTCHA_TYPE', 'blockPuzzle');
  const captchaType = parseCaptchaType(captchaTypeRaw);
  if (captchaType === null) {
    throw new Error(`YUDAO_CAPTCHA_TYPE 只能是 blockPuzzle、clickWord、pictureWord：${captchaTypeRaw}`);
  }
  const logLevel = value(env, 'YUDAO_LOG_LEVEL', 'info').toLowerCase();
  if (!(LOG_LEVELS as readonly string[]).includes(logLevel)) {
    throw new Error(`YUDAO_LOG_LEVEL 只能是 ${LOG_LEVELS.join('、')}：${logLevel}`);
  }
  const addr = parseAddr(value(env, 'YUDAO_SERVER_ADDR', '127.0.0.1:48080'));
  let encryptor: Encryptor;
  try {
    encryptor = new Encryptor(value(env, 'YUDAO_ENCRYPTOR_PASSWORD', DEFAULT_ENCRYPTOR_PASSWORD));
  } catch (error) {
    throw new Error(`YUDAO_ENCRYPTOR_PASSWORD 不正确：${(error as Error).message}`, { cause: error });
  }
  const smsCode = {
    beginCode: parseSmsCodeBound(env, 'YUDAO_SMS_CODE_BEGIN', 100_000),
    endCode: parseSmsCodeBound(env, 'YUDAO_SMS_CODE_END', 999_999),
  };
  const smsCodeError = validateSmsCodeRange(smsCode.beginCode, smsCode.endCode);
  if (smsCodeError !== null) {
    throw new Error(`YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END 不合法：${smsCodeError}`);
  }
  return {
    databaseUrl,
    databaseMaxOpenConns: maxOpen,
    jobCluster: parseBoolean('YUDAO_JOB_CLUSTER_ENABLE', value(env, 'YUDAO_JOB_CLUSTER_ENABLE', 'false')),
    redisUrl: value(env, 'YUDAO_REDIS_URL', 'redis://127.0.0.1:6379/0'),
    host: addr.host,
    port: addr.port,
    timeZone,
    captchaEnable: parseBoolean('YUDAO_CAPTCHA_ENABLE', value(env, 'YUDAO_CAPTCHA_ENABLE', 'true')),
    captchaType,
    captchaWaterMark: value(env, 'YUDAO_CAPTCHA_WATER_MARK', '芋道源码'),
    logLevel: logLevel as LogLevel,
    openAPIEnable: parseBoolean('YUDAO_OPENAPI_ENABLE', value(env, 'YUDAO_OPENAPI_ENABLE', 'false')),
    accessLogEnable: parseBoolean('YUDAO_ACCESS_LOG_ENABLE', value(env, 'YUDAO_ACCESS_LOG_ENABLE', 'true')),
    websocketSender: senderConfig(env, 'websocket'),
    sseSender: senderConfig(env, 'sse'),
    websocket: {
      enable: parseBoolean('YUDAO_WEBSOCKET_ENABLE', value(env, 'YUDAO_WEBSOCKET_ENABLE', 'true')),
      credentialCheckIntervalMs: parseDuration(
        'YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL',
        value(env, 'YUDAO_WEBSOCKET_CREDENTIAL_CHECK_INTERVAL', '25s'),
      ),
    },
    sse: {
      enable: parseBoolean('YUDAO_SSE_ENABLE', value(env, 'YUDAO_SSE_ENABLE', 'false')),
      heartbeatIntervalMs: parseDuration('YUDAO_SSE_HEARTBEAT_INTERVAL', value(env, 'YUDAO_SSE_HEARTBEAT_INTERVAL', '25s')),
      emitterTimeoutMs: parseDuration('YUDAO_SSE_EMITTER_TIMEOUT', value(env, 'YUDAO_SSE_EMITTER_TIMEOUT', '30m')),
      retryIntervalMs: parseDuration('YUDAO_SSE_RETRY_INTERVAL', value(env, 'YUDAO_SSE_RETRY_INTERVAL', '5s')),
      sendTimeoutMs: parseDuration('YUDAO_SSE_SEND_TIMEOUT', value(env, 'YUDAO_SSE_SEND_TIMEOUT', '3s')),
      maxSendFailures: parsePositiveInt('YUDAO_SSE_MAX_SEND_FAILURES', value(env, 'YUDAO_SSE_MAX_SEND_FAILURES', '3')),
    },
    encryptor,
    socialApiBaseOverride: parseSocialApiBaseOverride(value(env, 'YUDAO_SOCIAL_API_BASE_OVERRIDE', '')),
    smsCode,
  };
}

/** 验证码范围的一端：非负整数，空或未设置时取默认值（同 Go strconv.Atoi，允许前导符号）。 */
function parseSmsCodeBound(env: Env, name: string, defaultValue: number): number {
  const text = env[name];
  if (text === undefined || text === '') {
    return defaultValue;
  }
  const parsed = /^[+-]?\d{1,15}$/.test(text) ? Number(text) : Number.NaN;
  if (!Number.isSafeInteger(parsed) || parsed < 0) {
    throw new Error(`${name} 只能是非负整数`);
  }
  return parsed === 0 ? 0 : parsed;
}

function senderConfig(env: Env, protocol: 'websocket' | 'sse'): SenderConfig {
  const prefix = 'YUDAO_' + protocol.toUpperCase() + '_SENDER_';
  const name = 'yudao-server-' + protocol;
  const type = value(env, prefix + 'TYPE', 'local').toLowerCase();
  let address = '';
  switch (type) {
    case 'local':
    case 'redis':
      break;
    case 'rabbitmq':
      address = value(env, 'YUDAO_RABBITMQ_URL', 'amqp://guest:guest@localhost:5672/%2f');
      break;
    case 'kafka':
      address = value(env, 'YUDAO_KAFKA_BOOTSTRAP_SERVERS', 'localhost:9092');
      break;
    case 'rocketmq':
      address = value(env, 'YUDAO_ROCKETMQ_NAME_SERVER', '127.0.0.1:9876');
      break;
    default:
      throw new Error(prefix + 'TYPE 不支持该发送器');
  }
  return {
    type, address,
    topic: value(env, prefix + 'TOPIC', name),
    group: value(env, prefix + 'CONSUMER_GROUP', name + '-consumer'),
    exchange: value(env, prefix + 'EXCHANGE', name + '-exchange'),
    queue: value(env, prefix + 'QUEUE', name + '-queue'),
  };
}
