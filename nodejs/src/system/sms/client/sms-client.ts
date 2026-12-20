/**
 * 短信渠道客户端的公共部分：SmsClient 接口、结果类型与请求、签名助手，对应 Java framework/sms/core/client 的 SmsClient、
 * AbstractSmsClient。各渠道一个文件（*-sms-client.ts），工厂见 sms-client-factory.ts，按 Go sms/client.go 移植。
 *
 * 请求的地址、头、请求体与签名逐步对照 Java 源码，时间与随机数由 SmsClientOptions 提供，单测用固定值与 Java 实测输出逐字节
 * 比对。与 Java 一致，不看响应状态码，按响应体 JSON 解析；传输失败只返回固定的阶段文案，不带请求地址（钉钉的 access_token
 * 在 URL 里）与底层错误。发送用社交登录模块的 node:http 传输：不走代理、不跟随重定向，连接 10 秒、整体 30 秒超时，响应体
 * 不超过 8 MiB。
 */
import { createHash, createHmac } from 'node:crypto';

import { quoteJson } from '../../../framework/apilog/json.js';
import { javaUtf8 } from '../../../framework/web/binding/content-disposition.js';
import { describe, type HttpTransport } from '../../social/provider/client.js';
import { classCastException, hutoolParseJson, type HValue, type KeyValue, type LocalDateTime, SmsJavaError, type WallClock } from '../hutool.js';

/** 渠道配置，对应 Java SmsChannelProperties（由 SmsChannelDO 复制）。 */
export interface SmsChannelProperties {
  readonly id: bigint;
  readonly signature: string | null;
  readonly code: string;
  readonly apiKey: string | null;
  readonly apiSecret: string | null;
  readonly callbackUrl: string | null;
}

/** 发送结果，对应 Java SmsSendRespDTO。 */
export interface SmsSendResult {
  readonly success: boolean;
  readonly apiCode: string | null;
  readonly apiMsg: string | null;
  readonly apiRequestId: string | null;
  readonly serialNo: string | null;
}

/** 接收结果，对应 Java SmsReceiveRespDTO。receiveTime 是服务时区的墙上时间。 */
export interface SmsReceiveResult {
  readonly success: boolean | null;
  readonly errorCode: string | null;
  readonly errorMsg: string | null;
  readonly mobile: string | null;
  readonly receiveTime: LocalDateTime | null;
  readonly serialNo: string | null;
  readonly logId: bigint | null;
}

/** 渠道侧的短信模板，对应 Java SmsTemplateRespDTO。 */
export interface SmsTemplateResult {
  readonly id: string | null;
  readonly content: string | null;
  readonly auditStatus: number | null;
  readonly auditReason: string | null;
}

/** 渠道客户端，对应 Java SmsClient。 */
export interface SmsClient {
  /** 发送短信。抛错对应 Java sendSms 抛出的异常（调用方记 EXCEPTION）。 */
  sendSms(logId: bigint, mobile: string, apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult>;
  /** 解析回调报文。抛错对应 Java 解析时抛出的异常（回调按系统异常）。 */
  parseReceiveStatus(text: string): SmsReceiveResult[];
  /** 查询渠道侧模板，null 表示不存在。抛错时调用方把 rootCauseMessage 拼进 1_002_012_002。 */
  getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null>;
}

/** 请求渠道失败，文案按阶段固定，不含请求地址与底层错误。 */
export class SmsChannelError extends Error {
  constructor(
    message: string,
    readonly timeout: boolean = false,
  ) {
    super(message);
    this.name = 'SmsChannelError';
  }
}

export const NOT_JSON = '响应不是合法的 JSON';

/** ExceptionUtil.getRootCauseMessage：带 Java 类名的错误为「类名: 消息」，其它为错误文案。 */
export function rootCauseMessage(error: unknown): string {
  if (error instanceof SmsJavaError) {
    return error.message;
  }
  return error instanceof Error ? error.message : String(error);
}

/** 创建客户端时的可替换项，缺省即生产配置。 */
export interface SmsClientOptions {
  /** 回调里 LocalDateTime 的时区（服务配置的时区）。 */
  readonly wallClock: WallClock;
  readonly transport?: HttpTransport;
  /** 签名用的当前时间（毫秒）。 */
  readonly now?: () => number;
  /** 阿里云签名随机数与钉钉模拟短信的流水号（Java IdUtil.randomUUID、StrUtil.uuid）。 */
  readonly uuid?: () => string;
  /** 测试用：把渠道地址改成本地地址，路径与查询串保持不变；Host 头仍是渠道的域名。 */
  readonly rewriteUrl?: (url: string) => string;
}


export interface BaseOptions {
  readonly transport: HttpTransport;
  readonly wallClock: WallClock;
  readonly now: () => number;
  readonly uuid: () => string;
  readonly rewriteUrl: ((url: string) => string) | null;
}

export type Header = readonly [string, string];

const CONNECT_FAILURES = new Set(['域名解析失败', '连接被拒绝', '证书校验失败', 'TLS 握手失败']);

function classifyTransportError(error: unknown): SmsChannelError {
  const kind = describe(error);
  if (kind === '超时') {
    return new SmsChannelError('请求短信渠道超时', true);
  }
  if (kind === '响应体超过上限') {
    return new SmsChannelError('读取短信渠道响应失败');
  }
  if (CONNECT_FAILURES.has(kind)) {
    return new SmsChannelError('连接短信渠道失败');
  }
  return new SmsChannelError('请求短信渠道失败');
}

export class Base {
  constructor(
    readonly apiKey: string,
    readonly apiSecret: string,
    readonly signature: string | null,
    readonly callbackUrl: string | null,
    readonly options: BaseOptions,
  ) {}

  now(): number {
    return this.options.now();
  }

  uuid(): string {
    return this.options.uuid();
  }

  /** 发一次请求并返回响应体文本，不看状态码（同 Hutool HttpUtils#post、get）。host 是请求的 Host 头。 */
  async roundTrip(method: 'GET' | 'POST', url: string, host: string, headers: readonly Header[], body: string | null): Promise<string> {
    const target = this.options.rewriteUrl === null ? url : this.options.rewriteUrl(url);
    let response;
    try {
      response = await this.options.transport({
        method,
        url: target,
        host,
        // Host 头由传输按 host 发送（JDK 的 HttpURLConnection 同样忽略显式设置的 Host 头）
        headers: headers.filter(([name]) => name.toLowerCase() !== 'host'),
        body: body === null ? null : Buffer.from(body, 'utf8'),
      });
    } catch (error) {
      throw classifyTransportError(error);
    }
    return javaUtf8(response.body);
  }

  /** roundTrip 之后按 JSONUtil.parseObj 解析。 */
  async requestObject(method: 'GET' | 'POST', url: string, host: string, headers: readonly Header[], body: string | null): Promise<HValue> {
    const text = await this.roundTrip(method, url, host, headers, body);
    try {
      return hutoolParseJson(text, false);
    } catch {
      throw new SmsChannelError(NOT_JSON);
    }
  }

  receiveTime(object: HValue, key: string): LocalDateTime | null {
    return object.get(key)?.localDateTime(this.options.wallClock) ?? null;
  }
}

export function sha256Hex(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

export function hmacSha256(key: Buffer | string, text: string): Buffer {
  return createHmac('sha256', key).update(text, 'utf8').digest();
}

/** yudao JsonUtils.toJsonString(LinkedHashMap)：按条目顺序写，值按 Jackson 的写法。 */
export function jacksonObjectJson(entries: readonly KeyValue[]): string {
  return `{${entries.map((entry) => `${quoteJson(entry.key)}:${entry.value.toJson()}`).join(',')}}`;
}

/** 按 UTC 格式化（Java FastDateFormat 指定 GMT / UTC 时区）：`2006-01-02T15:04:05Z`、`20060102T150405Z`、`2006-01-02`。 */
export function utcIso(millis: number): string {
  return `${new Date(millis).toISOString().slice(0, 19)}Z`;
}

export function utcCompact(millis: number): string {
  return utcIso(millis).replaceAll('-', '').replaceAll(':', '');
}

export function utcDate(millis: number): string {
  return new Date(millis).toISOString().slice(0, 10);
}

/** 回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。 */
export function castItem(item: HValue): HValue {
  if (item.kind === 'object') {
    return item;
  }
  throw classCastException(item.javaClassName());
}

/** JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。 */
export function parseItemArray(text: string): HValue[] {
  return hutoolParseJson(text, true).items.map(castItem);
}
