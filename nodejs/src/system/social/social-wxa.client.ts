/**
 * 微信小程序服务端接口：access_token、订阅模板列表、发送订阅消息，按 wx-java 4.8.6-20261108.214338
 * （BaseWxMaServiceImpl、WxMaSubscribeServiceImpl、WxMaRedisBetterConfigImpl、WxMaSubscribeMessage）移植。
 *
 * - access_token 存 Redis：键 `{keyPrefix}:access_token:{appid}`，过期时间为 expires_in - 200 秒，剩余不足 2 秒视为过期；
 *   刷新在进程内按键合并并发请求（wx-java 用 Redis 分布式锁，这里没有）。
 * - 请求带 access_token 参数；errcode 为 40001、40014、42001 时清掉缓存的令牌并重试一次（令牌值与本次使用的一致才清）；
 *   errcode 为 -1（系统繁忙）时按 1、2、4、8、16 秒退避，最多重试 5 次，之后报「微信服务端异常，超出重试次数！」。
 * - 外部请求用 provider/client.ts 的 nodeTransport：不读代理环境变量、不跟随重定向、连接 10 秒、整体 30 秒超时、响应体上限
 *   8 MiB。测试开关 baseOverride 把请求改发到本机地址，路径与查询串不变，Host 头保留 api.weixin.qq.com。
 * - HTTP 非 2xx、网络错误、响应为空或不是 JSON 对象时 wx-java 抛运行时异常（不是 WxErrorException），这里抛 SystemError；
 *   日志只记固定分类，不记请求地址（含 access_token、密钥）、响应原文与底层错误文本。
 */
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { hasText } from '../../framework/common/util/string/string.js';
import { getLogger } from '../../framework/config/logger.js';
import type { RedisClient } from '../../framework/redis/redis.js';
import { describe, formEncode, type HttpRequest, type HttpTransport, nodeTransport } from './provider/client.js';

const logger = getLogger('social');

const API_HOST = 'api.weixin.qq.com';

/** WxConsts.ACCESS_TOKEN_ERROR_CODES：令牌无效、不合法、过期。 */
const ACCESS_TOKEN_ERROR_CODES: ReadonlySet<number> = new Set([40001, 40014, 42001]);

/** BaseWxMaServiceImpl 的 maxRetryTimes、retrySleepMillis。 */
const MAX_RETRY_TIMES = 5;
const DEFAULT_RETRY_SLEEP_MS = 1000;

/** WxMaRedisBetterConfigImpl：expiresIn - 200 秒后过期；剩余不足 2 秒视为过期。 */
const TOKEN_EXPIRE_ADVANCE_SECONDS = 200;
const TOKEN_EXPIRED_BELOW_SECONDS = 2;

/** 小程序凭据：应用编号与密钥。 */
export interface WxaCredentials {
  appid: string;
  secret: string;
}

/** WxErrorException：微信返回 errcode 非 0，或重试耗尽。 */
export class WxaError extends Error {
  constructor(
    readonly errcode: number,
    readonly errmsg: string,
  ) {
    super(`错误代码：${errcode}, 错误信息：${errmsg}`);
    this.name = 'WxaError';
  }
}

/** TemplateInfo：订阅模板。 */
export interface TemplateInfo {
  priTmplId: string | null;
  title: string | null;
  content: string | null;
  example: string | null;
  type: number;
}

/** 本客户端用到的 Redis 命令。 */
export interface WxaRedis {
  get(key: string): Promise<string | null>;
  /** 剩余秒数；键不存在为 -2，没有过期时间为 -1。 */
  ttl(key: string): Promise<number>;
  setEx(key: string, value: string, seconds: number): Promise<void>;
  del(key: string): Promise<void>;
}

/** 把 node-redis 客户端适配成 {@link WxaRedis}。 */
export function adaptRedis(redis: RedisClient): WxaRedis {
  return {
    get: async (key) => {
      const value = await redis.get(key);
      return value === null || value === undefined ? null : String(value);
    },
    ttl: async (key) => Number(await redis.ttl(key)),
    setEx: async (key, value, seconds) => {
      await redis.set(key, value, { expiration: { type: 'EX', value: seconds } });
    },
    del: async (key) => {
      await redis.del(key);
    },
  };
}

export interface WxaClientOptions {
  redis: WxaRedis;
  /** Redis 键前缀，对应 yaml 的 wx.miniapp.config-storage.key-prefix（`wa`）。 */
  keyPrefix: string;
  /** 测试用：请求改发到该地址（如 http://127.0.0.1:8080），路径与查询串不变；空串为真实平台。 */
  baseOverride?: string;
  transport?: HttpTransport;
  /** 系统繁忙（-1）重试的基础间隔，默认 1000 毫秒，第 n 次重试等待 基础间隔 × 2^(n-1)。 */
  retrySleepMs?: number;
  /** 测试用：替换等待。 */
  sleep?: (ms: number) => Promise<void>;
}

/** 订阅消息的一项内容（WxMaSubscribeMessage.MsgData）。 */
export interface MsgData {
  name: string;
  value: string;
}

/** WxMaSubscribeMessage。 */
export interface SubscribeMessage {
  toUser: string | null;
  templateId: string | null;
  page: string | null;
  miniprogramState: string | null;
  lang: string | null;
  data: MsgData[] | null;
}

const NUMBER_PATTERN = /[^0-9.-]/gu;
const NUMBER_VALID_PATTERN = /^(?:-?\d+\.?\d*|-?\.\d+)$/u;
const LETTER_PATTERN = /[^a-zA-Z]/gu;
const SYMBOL_PATTERN = /[a-zA-Z0-9\u4e00-\u9fa5]/gu;
const PHONE_PATTERN = /[^0-9+-]/gu;
const NAME_PATTERN = /[^\u4e00-\u9fa5a-zA-Z \u00b7.\u3001\uff0c\u3002-]/gu;
const CHARACTER_STRING_PATTERN = /[\u4e00-\u9fa5]/gu;
const CHINESE_PATTERN = /[\u4e00-\u9fa5]/u;
const PHRASE_PATTERN = /[^\u4e00-\u9fa5]/gu;

/** StringUtils.isBlank（Character#isWhitespace，不含不换行空格 U+00A0、U+2007、U+202F）：null、空串或只有空白字符。 */
function isBlank(value: string | null): boolean {
  return !hasText(value);
}

/** Java String#substring 按 UTF-16 码元，这里同样用 slice。 */
function sub(value: string, end: number): string {
  return value.slice(0, end);
}

/**
 * WxMaSubscribeMessage#resetValue：按字段名前缀把值裁剪成微信要求的格式（空值改为 `-`，thing 超过 20 个字符截成 17 个加
 * `...`，number、letter、symbol 等先过滤非法字符再限制长度）。前缀判断顺序同 wx-java。
 */
export function resetValue(name: string, input: string | null): string {
  if (isBlank(input)) {
    return '-';
  }
  let value = input as string;
  if (name.startsWith('thing') && value.length > 20) {
    value = `${sub(value, 17)}...`;
  } else if (name.startsWith('number')) {
    value = value.replace(NUMBER_PATTERN, '');
    if (!NUMBER_VALID_PATTERN.test(value)) {
      value = '0';
    }
    if (value.length > 32) {
      value = sub(value, 32);
    }
  } else if (name.startsWith('letter')) {
    value = value.replace(LETTER_PATTERN, '');
    if (value === '') {
      value = 'A';
    }
    if (value.length > 32) {
      value = sub(value, 32);
    }
  } else if (name.startsWith('symbol')) {
    value = value.replace(SYMBOL_PATTERN, '');
    if (value === '') {
      value = '-';
    }
    if (value.length > 5) {
      value = sub(value, 5);
    }
  } else if (name.startsWith('character_string')) {
    value = value.replace(CHARACTER_STRING_PATTERN, '');
    if (value === '') {
      value = '0';
    }
    if (value.length > 32) {
      value = sub(value, 32);
    }
  } else if (name.startsWith('phone_number')) {
    value = value.replace(PHONE_PATTERN, '');
    // 只允许一个前导 + 号，且必须在开头
    value = value.startsWith('+') ? `+${value.slice(1).replaceAll('+', '')}` : value.replaceAll('+', '');
    if (value === '') {
      value = '0';
    }
    if (value.length > 17) {
      value = sub(value, 17);
    }
  } else if (name.startsWith('car_number')) {
    if (value.length > 8) {
      value = sub(value, 8);
    }
  } else if (name.startsWith('name')) {
    value = value.replace(NAME_PATTERN, '');
    if (value === '') {
      value = '-';
    }
    if (CHINESE_PATTERN.test(value)) {
      if (value.length > 10) {
        value = `${sub(value, 7)}...`;
      }
    } else if (value.length > 20) {
      value = `${sub(value, 17)}...`;
    }
  } else if (name.startsWith('phrase')) {
    value = value.replace(PHRASE_PATTERN, '');
    if (value === '') {
      value = '好';
    }
    if (value.length > 5) {
      value = sub(value, 5);
    }
  }
  return value;
}

/** WxMaSubscribeMessage#addData：内容先经 resetValue 处理。 */
export function addData(message: SubscribeMessage, name: string, value: string | null): void {
  if (message.data === null) {
    message.data = [];
  }
  message.data.push({ name, value: resetValue(name, value) });
}

/**
 * WxMaSubscribeMessageGsonAdapter：touser、template_id 必写（null 时 Gson 不输出该属性，这里同样省略），page、
 * miniprogram_state、lang 非 null 才写，data 总是写出一个对象（同名取后一项的值，位置保持第一次出现处）。
 */
export function subscribeMessageJson(message: SubscribeMessage): string {
  const body: Record<string, unknown> = {};
  if (message.toUser !== null) {
    body.touser = message.toUser;
  }
  if (message.templateId !== null) {
    body.template_id = message.templateId;
  }
  if (message.page !== null) {
    body.page = message.page;
  }
  if (message.miniprogramState !== null) {
    body.miniprogram_state = message.miniprogramState;
  }
  if (message.lang !== null) {
    body.lang = message.lang;
  }
  const data = new Map<string, { value: string }>();
  for (const item of message.data ?? []) {
    data.set(item.name, { value: item.value });
  }
  body.data = Object.fromEntries(data);
  return JSON.stringify(body);
}

type JsonObject = Record<string, unknown>;

/** Gson 读 int：数字或数字文本，其余为 0。 */
function toInt(value: unknown): number {
  if (typeof value === 'number') {
    return Math.trunc(value);
  }
  if (typeof value === 'string' && /^-?\d+$/u.test(value.trim())) {
    return Number(value.trim());
  }
  return 0;
}

/** Gson 读 String：字符串原样，数字与布尔转文本，其余为 null。 */
function toText(value: unknown): string | null {
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  return null;
}

function isObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export class WxaClient {
  private readonly redis: WxaRedis;
  private readonly keyPrefix: string;
  private readonly base: string;
  private readonly transport: HttpTransport;
  private readonly retrySleepMs: number;
  private readonly sleep: (ms: number) => Promise<void>;
  /** 同一个应用并发刷新令牌时合并成一次请求。 */
  private readonly refreshing = new Map<string, Promise<string>>();

  constructor(options: WxaClientOptions) {
    this.redis = options.redis;
    this.keyPrefix = options.keyPrefix;
    this.base = (options.baseOverride ?? '').replace(/\/+$/u, '');
    this.transport = options.transport ?? nodeTransport;
    this.retrySleepMs = options.retrySleepMs ?? DEFAULT_RETRY_SLEEP_MS;
    this.sleep = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  }

  /** WxMaSubscribeServiceImpl#getTemplateList：个人模板列表。响应缺少 data 数组时 wx-java 空指针，这里抛 SystemError。 */
  async getTemplateList(credentials: WxaCredentials): Promise<TemplateInfo[]> {
    const object = await this.execute(credentials, 'GET', '/wxaapi/newtmpl/gettemplate', null);
    const data = object.data;
    if (!Array.isArray(data)) {
      throw new SystemError('微信订阅模板列表响应缺少 data 数组');
    }
    return data.map((item): TemplateInfo => {
      const entry = isObject(item) ? item : {};
      return {
        priTmplId: toText(entry.priTmplId),
        title: toText(entry.title),
        content: toText(entry.content),
        example: toText(entry.example),
        type: toInt(entry.type),
      };
    });
  }

  /** WxMaSubscribeServiceImpl#sendSubscribeMsg：errcode 非 0 抛 WxaError；响应没有 errcode 时 wx-java 空指针，这里抛 SystemError。 */
  async sendSubscribeMessage(credentials: WxaCredentials, message: SubscribeMessage): Promise<void> {
    const object = await this.execute(credentials, 'POST', '/cgi-bin/message/subscribe/send', subscribeMessageJson(message));
    if (!('errcode' in object)) {
      throw new SystemError('微信订阅消息发送响应缺少 errcode');
    }
    const errcode = toInt(object.errcode);
    if (errcode !== 0) {
      throw new WxaError(errcode, toText(object.errmsg) ?? '');
    }
  }

  /** 取 access_token：缓存里剩余不少于 2 秒就直接用，否则请求微信并写回缓存。 */
  getAccessToken(credentials: WxaCredentials, forceRefresh = false): Promise<string> {
    return this.accessToken(credentials, forceRefresh);
  }

  private tokenKey(credentials: WxaCredentials): string {
    return `${this.keyPrefix}:access_token:${credentials.appid}`;
  }

  private async accessToken(credentials: WxaCredentials, forceRefresh: boolean): Promise<string> {
    const key = this.tokenKey(credentials);
    if (!forceRefresh) {
      const cached = await this.cachedToken(key);
      if (cached !== null) {
        return cached;
      }
    }
    const pending = this.refreshing.get(key);
    if (pending !== undefined) {
      return pending;
    }
    const refresh = (async () => {
      // 取到刷新资格后再看一次：别的请求刚写入时不重复请求
      if (!forceRefresh) {
        const cached = await this.cachedToken(key);
        if (cached !== null) {
          return cached;
        }
      }
      return this.requestAccessToken(credentials, key);
    })().finally(() => {
      this.refreshing.delete(key);
    });
    this.refreshing.set(key, refresh);
    return refresh;
  }

  /** isAccessTokenExpired（剩余秒数不足 2）为否时返回缓存的令牌。 */
  private async cachedToken(key: string): Promise<string | null> {
    const ttl = await this.redis.ttl(key);
    if (ttl < TOKEN_EXPIRED_BELOW_SECONDS) {
      return null;
    }
    return this.redis.get(key);
  }

  /** GET /cgi-bin/token?grant_type=client_credential&appid=&secret=，成功后写缓存（expires_in - 200 秒）。 */
  private async requestAccessToken(credentials: WxaCredentials, key: string): Promise<string> {
    if (credentials.appid === '') {
      // 空的应用编号微信返回 41002，不必发请求
      throw new WxaError(41002, 'appid missing');
    }
    const path = `/cgi-bin/token?grant_type=client_credential&appid=${formEncode(credentials.appid)}&secret=${formEncode(credentials.secret)}`;
    const object = await this.send('GET', path, null);
    const accessToken = toText(object.access_token);
    if (accessToken === null) {
      throw new SystemError('微信 access_token 响应缺少 access_token');
    }
    // WxAccessToken#expiresIn 缺省 -1，写缓存的过期秒数不为正时 Redis 拒绝，wx-java 随之失败；这里不缓存、仅本次使用
    const seconds = ('expires_in' in object ? toInt(object.expires_in) : -1) - TOKEN_EXPIRE_ADVANCE_SECONDS;
    if (seconds > 0) {
      await this.redis.setEx(key, accessToken, seconds);
    }
    return accessToken;
  }

  /** executeWithRetry：系统繁忙（-1）退避重试，其余错误原样抛出。 */
  private async execute(credentials: WxaCredentials, method: 'GET' | 'POST', path: string, body: string | null): Promise<JsonObject> {
    let retryTimes = 0;
    for (;;) {
      try {
        return await this.executeInternal(credentials, method, path, body, false);
      } catch (error) {
        if (!(error instanceof WxaError)) {
          throw error;
        }
        if (retryTimes + 1 > MAX_RETRY_TIMES) {
          logger.warn({ errcode: error.errcode }, '[wxa] 重试达到最大次数');
          throw new WxaError(error.errcode, '微信服务端异常，超出重试次数！');
        }
        if (error.errcode !== -1) {
          throw error;
        }
        const wait = this.retrySleepMs * 2 ** retryTimes;
        logger.warn({ wait, attempt: retryTimes + 1 }, '[wxa] 微信系统繁忙，稍后重试');
        await this.sleep(wait);
        retryTimes++;
      }
    }
  }

  /** executeInternal：带令牌请求；令牌失效类错误清掉缓存并重试一次。 */
  private async executeInternal(
    credentials: WxaCredentials,
    method: 'GET' | 'POST',
    path: string,
    body: string | null,
    doNotAutoRefresh: boolean,
  ): Promise<JsonObject> {
    const accessToken = await this.accessToken(credentials, false);
    try {
      return await this.send(method, `${path}?access_token=${accessToken}`, body);
    } catch (error) {
      if (error instanceof WxaError && ACCESS_TOKEN_ERROR_CODES.has(error.errcode)) {
        const key = this.tokenKey(credentials);
        // 缓存里的令牌仍是本次用的这个才清：别的请求可能已经换了新令牌
        if ((await this.redis.get(key)) === accessToken) {
          await this.redis.del(key);
        }
        if (!doNotAutoRefresh) {
          logger.warn({ errcode: error.errcode }, '[wxa] access_token 失效，重新获取后重试');
          return this.executeInternal(credentials, method, path, body, true);
        }
      }
      throw error;
    }
  }

  /** 发一次请求并按 SimpleGet/PostRequestExecutor#handleResponse 检查 errcode。 */
  private async send(method: 'GET' | 'POST', pathAndQuery: string, body: string | null): Promise<JsonObject> {
    const url = this.base === '' ? `https://${API_HOST}${pathAndQuery}` : this.base + pathAndQuery;
    const headers: Array<readonly [string, string]> = body === null ? [] : [['Content-Type', 'application/json; charset=UTF-8']];
    const request: HttpRequest = { method, url, host: API_HOST, headers, body: body === null ? null : Buffer.from(body, 'utf8') };
    let status: number;
    let text: string;
    try {
      const response = await this.transport(request);
      status = response.status;
      text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(response.body);
    } catch (error) {
      logger.warn({ error: describe(error) }, '[wxa] 请求微信小程序平台失败');
      throw new SystemError('请求微信小程序平台失败');
    }
    if (status < 200 || status > 299) {
      logger.warn({ status, length: text.length }, '[wxa] 微信小程序平台返回非 2xx 状态');
      throw new SystemError('微信小程序平台返回非 2xx 状态');
    }
    let value: unknown;
    try {
      value = text === '' ? undefined : JSON.parse(text);
    } catch {
      value = undefined;
    }
    if (!isObject(value)) {
      logger.warn({ status, length: text.length }, '[wxa] 微信小程序平台的响应不是 JSON 对象');
      throw new SystemError('微信小程序平台响应不是合法的 JSON 对象');
    }
    const errcode = toInt(value.errcode);
    if (errcode !== 0) {
      throw new WxaError(errcode, toText(value.errmsg) ?? '');
    }
    return value;
  }
}
