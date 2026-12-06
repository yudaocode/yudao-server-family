/**
 * 访问日志与错误日志的 request_params（ApiAccessLogFilter#buildApiAccessLog、GlobalExceptionHandler#buildExceptionLog）：
 * Servlet 参数表与 JSON 请求体，删除敏感键后输出。
 */
import { quoteJson, replaceLoneSurrogates, sanitizeJson } from './java-json.js';

/** ApiAccessLogFilter#SANITIZE_KEYS：访问日志与错误日志的请求参数里一律删除的键（区分大小写）。 */
export const DEFAULT_SANITIZE_KEYS: readonly string[] = [
  'password',
  'token',
  'accessToken',
  'refreshToken',
  'refresh_token',
  'oldPassword',
  'newPassword',
  'secret',
  'clientSecret',
  'client_secret',
  'apiKey',
  'apiSecret',
  'accessKey',
  'accessSecret',
  'privateKey',
  'privateKeyPassphrase',
];

function sanitizer(extra: readonly string[]): (key: string) => boolean {
  return (key) => extra.includes(key) || DEFAULT_SANITIZE_KEYS.includes(key);
}

/** Java String#hashCode：按 UTF-16 码元 h = 31*h + c（32 位无符号）。 */
export function javaStringHash(text: string): number {
  let hash = 0;
  for (let i = 0; i < text.length; i++) {
    hash = (Math.imul(31, hash) + text.charCodeAt(i)) | 0;
  }
  return hash >>> 0;
}

/**
 * Java HashMap 的遍历顺序：容量从 16 起按负载因子 0.75 翻倍，桶号是 hashCode 扰动（h ^ h>>>16）后取低位，同桶内按插入顺序
 * （扩容拆分保持相对顺序；同桶超过 8 个转红黑树的情况不模拟，与 Go 相同）。
 */
export function javaHashMapOrder(names: readonly string[]): string[] {
  let capacity = 16;
  while (names.length > (capacity * 3) / 4) {
    capacity *= 2;
  }
  const mask = capacity - 1;
  const bucket = (name: string): number => {
    const hash = javaStringHash(name);
    return ((hash ^ (hash >>> 16)) & mask) >>> 0;
  };
  // Array#sort 是稳定排序
  return names
    .map((name) => ({ name, bucket: bucket(name) }))
    .sort((a, b) => a.bucket - b.bucket)
    .map((item) => item.name);
}

/**
 * hutool JakartaServletUtil#getParamMap 得到的 HashMap<String, String>：多值用逗号连接，遍历顺序按 Java HashMap。
 * 输入是 Servlet 参数表里的全部（名字, 值），查询串在前，再接请求体参数。
 */
export class ParamMap {
  private readonly names: string[];
  private readonly values = new Map<string, string[]>();

  constructor(params: ReadonlyArray<readonly [string, string]>) {
    const order: string[] = [];
    for (const [name, value] of params) {
      const values = this.values.get(name);
      if (values === undefined) {
        order.push(name);
        this.values.set(name, [value]);
      } else {
        values.push(value);
      }
    }
    this.names = javaHashMapOrder(order);
  }

  /** 参数表为空（删除敏感键之前判断，与 CollUtil.isEmpty 一致）。 */
  get empty(): boolean {
    return this.names.length === 0;
  }

  /** Jackson 输出的 JSON 对象（MapUtil.removeAny 删除注解与默认的敏感键后，顺序不变）。 */
  json(extra: readonly string[]): string {
    const isSanitized = sanitizer(extra);
    const fields = this.names
      .filter((name) => !isSanitized(name))
      .map((name) => `${quoteJson(name)}:${quoteJson((this.values.get(name) ?? []).join(','))}`);
    return `{${fields.join(',')}}`;
  }
}

function bodyJson(body: Buffer | null, extra: readonly string[]): string {
  const sanitized = sanitizeJson(body, sanitizer(extra));
  return sanitized === null ? 'null' : quoteJson(sanitized);
}

/**
 * 访问日志的 request_params：`{"query":<参数表 JSON 的字符串或 null>,"body":<脱敏后 JSON 的字符串或 null>}`。
 * body 是 JSON 请求的请求体（非 JSON 请求为 null）。
 */
export function accessRequestParams(params: ParamMap, body: Buffer | null, extra: readonly string[]): string {
  const query = params.empty ? 'null' : quoteJson(params.json(extra));
  return `{"query":${query},"body":${bodyJson(body, extra)}}`;
}

/** 错误日志的 request_params：query 是 JSON 对象（没有参数时为 {}），body 同访问日志。 */
export function errorRequestParams(params: ParamMap, body: Buffer | null, extra: readonly string[]): string {
  return `{"query":${params.json(extra)},"body":${bodyJson(body, extra)}}`;
}

/**
 * yudao StrUtils#maxLength(str, max)（hutool StrUtil.maxLength(str, max-3)）：按 UTF-16 码元计数，超过 max-3 时取前 max-3
 * 个码元再接 `...`。截断处落单的代理项按 MySQL Connector/J 写入时的结果记为 ?。
 */
export function maxLength(text: string, max: number): string {
  const limit = max - 3;
  if (text.length <= limit) {
    return text;
  }
  return `${replaceLoneSurrogates(text.slice(0, limit))}...`;
}
