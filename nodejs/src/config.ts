/**
 * 启动配置：只读环境变量，变量名与 Go、Rust 实现一致（YUDAO_*）。非法取值启动失败。
 */
import { type CaptchaType, parseCaptchaType } from './framework/captcha/captcha-engine.js';
import { ZoneClock } from './framework/db/zone-clock.js';
import { LOG_LEVELS, type LogLevel } from './framework/log/logger.js';

export interface AppConfig {
  readonly databaseUrl: string;
  readonly databaseMaxOpenConns: number;
  readonly redisUrl: string;
  readonly host: string;
  readonly port: number;
  readonly timeZone: string;
  readonly captchaEnable: boolean;
  readonly captchaType: CaptchaType;
  readonly captchaWaterMark: string;
  readonly logLevel: LogLevel;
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

export function loadConfig(env: Env = process.env): AppConfig {
  const databaseUrl = env.YUDAO_DATABASE_URL;
  if (databaseUrl === undefined || databaseUrl === '') {
    throw new Error('缺少 YUDAO_DATABASE_URL（mysql://用户:密码@主机:端口/库名）');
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
  return {
    databaseUrl,
    databaseMaxOpenConns: maxOpen,
    redisUrl: value(env, 'YUDAO_REDIS_URL', 'redis://127.0.0.1:6379/0'),
    host: addr.host,
    port: addr.port,
    timeZone,
    captchaEnable: parseBoolean('YUDAO_CAPTCHA_ENABLE', value(env, 'YUDAO_CAPTCHA_ENABLE', 'true')),
    captchaType,
    captchaWaterMark: value(env, 'YUDAO_CAPTCHA_WATER_MARK', '芋道源码'),
    logLevel: logLevel as LogLevel,
  };
}
