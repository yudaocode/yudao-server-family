/**
 * 五个短信渠道的客户端，对应 Java framework/sms/core/client/impl 下的 AliyunSmsClient、TencentSmsClient、HuaweiSmsClient、
 * QiniuSmsClient、DebugDingTalkSmsClient 与 SmsClientFactoryImpl#createSmsClient，按 Go sms/client.go 移植。
 *
 * 请求的地址、头、请求体与签名逐步对照 Java 源码，时间与随机数由 SmsClientOptions 提供，单测用固定值与 Java 实测输出逐字节
 * 比对。与 Java 一致，不看响应状态码，按响应体 JSON 解析；传输失败只返回固定的阶段文案，不带请求地址（钉钉的 access_token
 * 在 URL 里）与底层错误。发送用社交登录模块的 node:http 传输：不走代理、不跟随重定向，连接 10 秒、整体 30 秒超时，响应体
 * 不超过 8 MiB。
 */
import { createHash, createHmac, randomUUID } from 'node:crypto';

import { javaHashMapOrder } from '../../framework/apilog/params.js';
import { quoteJson } from '../../framework/apilog/json.js';
import { JavaJsonLimitError, JavaJsonSyntaxError, type JavaValue, parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { isBlank, javaTrim } from '../../framework/common/util/string/string.js';
import { javaUtf8 } from '../../framework/web/binding/content-disposition.js';
import { javaUrlEncode } from '../../framework/web/binding/params.js';
import { describe, type HttpTransport, nodeTransport } from '../social/provider/client.js';
import {
  fromJavaValue,
  hashMapEntries,
  type HValue,
  hutoolDecodeParamMap,
  hutoolParseJson,
  hutoolQuote,
  illegalArgument,
  javaParseInstantUtc,
  javaParseInteger,
  javaSplitSpaceLen,
  type KeyValue,
  linkedMapEntries,
  type LocalDateTime,
  nullPointer,
  percentCode,
  classCastException,
  SmsJavaError,
  subAfterLastSpace,
  subBeforeLastSpace,
  type WallClock,
} from './hutool.js';

/** 渠道编码，对应 Java SmsChannelEnum。 */
export const SmsChannelCode = {
  DEBUG_DING_TALK: 'DEBUG_DING_TALK',
  ALIYUN: 'ALIYUN',
  TENCENT: 'TENCENT',
  HUAWEI: 'HUAWEI',
  QINIU: 'QINIU',
} as const;

/** 短信模板的审核状态，对应 Java SmsTemplateAuditStatusEnum。 */
export const SmsAuditStatus = {
  CHECKING: 1,
  SUCCESS: 2,
  FAIL: 3,
} as const;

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

const NOT_JSON = '响应不是合法的 JSON';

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

/** 按渠道编码创建客户端，参数断言与异常文案同 Java 各构造函数。 */
export function createSmsClient(props: SmsChannelProperties, options: SmsClientOptions): SmsClient {
  if (!(Object.values(SmsChannelCode) as string[]).includes(props.code)) {
    // Java：Assert.notNull(channelEnum, String.format("渠道类型(%s) 为空", channelEnum))，此时 channelEnum 为 null
    throw illegalArgument('渠道类型(null) 为空');
  }
  const base = (apiKey: string, apiSecret: string): Base =>
    new Base(apiKey, apiSecret, props.signature, props.callbackUrl, {
      transport: options.transport ?? nodeTransport,
      wallClock: options.wallClock,
      now: options.now ?? Date.now,
      uuid: options.uuid ?? randomUUID,
      rewriteUrl: options.rewriteUrl ?? null,
    });
  if (props.code === SmsChannelCode.TENCENT) {
    // 腾讯云先断言 apiSecret，再断言 apiKey
    const secret = assertNotEmpty(props.apiSecret, 'apiSecret 不能为空');
    const key = assertNotEmpty(props.apiKey, 'apiKey 不能为空');
    if (javaSplitSpaceLen(javaTrim(key)) !== 2) {
      throw illegalArgument('腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]');
    }
    return new TencentClient(base(key, secret), subBeforeLastSpace(key), subAfterLastSpace(key));
  }
  const key = assertNotEmpty(props.apiKey, 'apiKey 不能为空');
  const secret = assertNotEmpty(props.apiSecret, 'apiSecret 不能为空');
  switch (props.code) {
    case SmsChannelCode.ALIYUN:
      return new AliyunClient(base(key, secret));
    case SmsChannelCode.HUAWEI:
      if (javaSplitSpaceLen(javaTrim(key)) !== 2) {
        throw illegalArgument('华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]');
      }
      return new HuaweiClient(base(key, secret), subBeforeLastSpace(key), subAfterLastSpace(key));
    case SmsChannelCode.QINIU:
      return new QiniuClient(base(key, secret));
    default:
      return new DingTalkClient(base(key, secret));
  }
}

/** Hutool Assert.notEmpty(String, message)：null 与空串都不行。 */
function assertNotEmpty(value: string | null, message: string): string {
  if (value === null || value === '') {
    throw illegalArgument(message);
  }
  return value;
}

// ========== 公共部分 ==========

interface BaseOptions {
  readonly transport: HttpTransport;
  readonly wallClock: WallClock;
  readonly now: () => number;
  readonly uuid: () => string;
  readonly rewriteUrl: ((url: string) => string) | null;
}

type Header = readonly [string, string];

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

class Base {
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

function sha256Hex(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

function hmacSha256(key: Buffer | string, text: string): Buffer {
  return createHmac('sha256', key).update(text, 'utf8').digest();
}

/** yudao JsonUtils.toJsonString(LinkedHashMap)：按条目顺序写，值按 Jackson 的写法。 */
function jacksonObjectJson(entries: readonly KeyValue[]): string {
  return `{${entries.map((entry) => `${quoteJson(entry.key)}:${entry.value.toJson()}`).join(',')}}`;
}

/** 按 UTC 格式化（Java FastDateFormat 指定 GMT / UTC 时区）：`2006-01-02T15:04:05Z`、`20060102T150405Z`、`2006-01-02`。 */
function utcIso(millis: number): string {
  return `${new Date(millis).toISOString().slice(0, 19)}Z`;
}

function utcCompact(millis: number): string {
  return utcIso(millis).replaceAll('-', '').replaceAll(':', '');
}

function utcDate(millis: number): string {
  return new Date(millis).toISOString().slice(0, 10);
}

/** 回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。 */
function castItem(item: HValue): HValue {
  if (item.kind === 'object') {
    return item;
  }
  throw classCastException(item.javaClassName());
}

/** JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。 */
function parseItemArray(text: string): HValue[] {
  return hutoolParseJson(text, true).items.map(castItem);
}

// ========== 阿里云 ==========

const ALIYUN_URL = 'https://dysmsapi.aliyuncs.com';
const ALIYUN_HOST = 'dysmsapi.aliyuncs.com';
const ALIYUN_VERSION = '2017-05-25';

class AliyunClient implements SmsClient {
  constructor(private readonly base: Base) {}

  async sendSms(logId: bigint, mobile: string, apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult> {
    if (this.base.signature === null || isBlank(this.base.signature)) {
      throw illegalArgument('短信签名不能为空');
    }
    const response = await this.request('SendSms', [
      ['PhoneNumbers', mobile],
      ['SignName', this.base.signature],
      ['TemplateCode', apiTemplateId],
      ['TemplateParam', jacksonObjectJson(linkedMapEntries(params))],
      ['OutId', logId.toString()],
    ]);
    const code = response.strOf('Code');
    return {
      success: code === 'OK',
      serialNo: response.strOf('BizId'),
      apiRequestId: response.strOf('RequestId'),
      apiCode: code,
      apiMsg: response.strOf('Message'),
    };
  }

  parseReceiveStatus(text: string): SmsReceiveResult[] {
    return parseItemArray(text).map((item) => ({
      success: item.get('success')?.boolean() ?? null,
      errorCode: item.strOf('err_code'),
      errorMsg: item.strOf('err_msg'),
      mobile: item.strOf('phone_number'),
      receiveTime: this.base.receiveTime(item, 'report_time'),
      serialNo: item.strOf('biz_id'),
      logId: item.get('out_id')?.long() ?? null,
    }));
  }

  async getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null> {
    const response = await this.request('GetSmsTemplate', [['TemplateCode', apiTemplateId]]);
    if (response.strOf('Code') !== 'OK') {
      return null;
    }
    const status = response.get('TemplateStatus')?.integer() ?? null;
    if (status === null) {
      throw nullPointer('Cannot invoke "java.lang.Integer.intValue()" because "templateStatus" is null');
    }
    let audit: number;
    switch (status) {
      case 0:
        audit = SmsAuditStatus.CHECKING;
        break;
      case 1:
        audit = SmsAuditStatus.SUCCESS;
        break;
      case 2:
        audit = SmsAuditStatus.FAIL;
        break;
      default:
        throw illegalArgument(`未知审核状态(${status})`);
    }
    return {
      id: response.strOf('TemplateCode'),
      content: response.strOf('TemplateContent'),
      auditStatus: audit,
      auditReason: response.strOf('Reason'),
    };
  }

  /** AliyunSmsClient#request（ACS3-HMAC-SHA256）。 */
  private request(apiName: string, query: Array<[string, string]>): Promise<HValue> {
    const sorted = [...query].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    const queryString = sorted.map(([name, value]) => `${percentCode(name)}=${percentCode(value)}`).join('&');
    // 空请求体，短信 API 是 RPC 接口，参数都在 query 里
    const hashedPayload = sha256Hex('');
    // TreeMap 的键顺序：host、x-acs-action、x-acs-content-sha256、x-acs-date、x-acs-signature-nonce、x-acs-version
    const headers: Header[] = [
      ['host', ALIYUN_HOST],
      ['x-acs-action', apiName],
      ['x-acs-content-sha256', hashedPayload],
      ['x-acs-date', utcIso(this.base.now())],
      ['x-acs-signature-nonce', this.base.uuid()],
      ['x-acs-version', ALIYUN_VERSION],
    ];
    const canonicalHeaders = headers.map(([name, value]) => `${name}:${javaTrim(value)}\n`).join('');
    const signed = headers.map(([name]) => name).join(';');
    const canonicalRequest = `POST\n/\n${queryString}\n${canonicalHeaders}\n${signed}\n${hashedPayload}`;
    const stringToSign = `ACS3-HMAC-SHA256\n${sha256Hex(canonicalRequest)}`;
    const signature = hmacSha256(this.base.apiSecret, stringToSign).toString('hex');
    headers.push(
      ['Authorization', `ACS3-HMAC-SHA256 Credential=${this.base.apiKey}, SignedHeaders=${signed}, Signature=${signature}`],
      // Hutool 的 POST 默认表单类型
      ['Content-Type', 'application/x-www-form-urlencoded;charset=UTF-8'],
    );
    return this.base.requestObject('POST', `${ALIYUN_URL}?${queryString}`, ALIYUN_HOST, headers, '');
  }
}

// ========== 腾讯云 ==========

const TENCENT_HOST = 'sms.tencentcloudapi.com';
const TENCENT_VERSION = '2021-01-11';
const TENCENT_REGION = 'ap-guangzhou';

/** statusResult.get(key).toString()：缺少键抛 NullPointerException，值为 JSON null 时是 "null"。 */
function requiredText(object: HValue, key: string): string {
  const item = object.get(key);
  if (item === undefined) {
    throw nullPointer('Cannot invoke "Object.toString()" because the return value of "cn.hutool.json.JSONObject.get(Object)" is null');
  }
  return item.str() ?? 'null';
}

class TencentClient implements SmsClient {
  constructor(
    private readonly base: Base,
    readonly secretId: string,
    readonly sdkAppId: string,
  ) {}

  async sendSms(_logId: bigint, mobile: string, apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult> {
    // TreeMap 的键顺序；SignName 为 null 时 Hutool 不写该键
    let body = `{"PhoneNumberSet":[${hutoolQuote(mobile)}]`;
    if (this.base.signature !== null) {
      body += `,"SignName":${hutoolQuote(this.base.signature)}`;
    }
    body += `,"SmsSdkAppId":${hutoolQuote(this.sdkAppId)},"TemplateId":${hutoolQuote(apiTemplateId)}`;
    body += `,"TemplateParamSet":[${params.map((param) => hutoolQuote(param.value.toJavaString())).join(',')}]}`;
    const response = await this.request('SendSms', body);

    const responseResult = response.objectOf('Response');
    if (responseResult === null) {
      throw nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getJSONObject(String)" because "responseResult" is null');
    }
    const failure = responseResult.objectOf('Error');
    if (failure !== null) {
      return {
        success: false,
        apiRequestId: responseResult.strOf('RequestId'),
        apiCode: failure.strOf('Code'),
        apiMsg: failure.strOf('Message'),
        serialNo: null,
      };
    }
    const statuses = responseResult.arrayOf('SendStatusSet');
    if (statuses === null) {
      throw nullPointer(
        'Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null',
      );
    }
    const sendResult = statuses.objectAt(0);
    if (sendResult === null) {
      throw nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null');
    }
    return {
      success: sendResult.strOf('Code') === 'Ok',
      apiRequestId: responseResult.strOf('RequestId'),
      serialNo: sendResult.strOf('SerialNo'),
      apiMsg: sendResult.strOf('Message'),
      apiCode: null,
    };
  }

  parseReceiveStatus(text: string): SmsReceiveResult[] {
    return parseItemArray(text).map((item) => ({
      success: item.strOf('report_status') === 'SUCCESS',
      errorCode: item.strOf('errmsg'),
      errorMsg: item.strOf('description'),
      mobile: item.strOf('mobile'),
      receiveTime: this.base.receiveTime(item, 'user_receive_time'),
      serialNo: item.strOf('sid'),
      logId: null,
    }));
  }

  async getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null> {
    // Integer.valueOf(apiTemplateId) 先于请求执行
    const templateId = javaParseInteger(apiTemplateId, 32);
    const response = await this.request('DescribeSmsTemplateList', `{"International":0,"TemplateIdSet":[${templateId}]}`);
    const responseResult = response.objectOf('Response');
    if (responseResult === null) {
      throw nullPointer(
        'Cannot invoke "cn.hutool.json.JSONObject.getJSONArray(String)" because the return value of "cn.hutool.json.JSONObject.getJSONObject(String)" is null',
      );
    }
    const statuses = responseResult.arrayOf('DescribeTemplateStatusSet');
    if (statuses === null) {
      throw nullPointer(
        'Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null',
      );
    }
    const statusResult = statuses.objectAt(0);
    if (statusResult === null) {
      throw nullPointer('Cannot invoke "cn.hutool.json.JSONObject.get(Object)" because "statusResult" is null');
    }
    // 按 Java 的求值顺序：TemplateContent、StatusCode、ReviewReply
    const content = requiredText(statusResult, 'TemplateContent');
    const code = statusResult.get('StatusCode')?.integer() ?? null;
    if (code === null) {
      throw nullPointer(
        'Cannot invoke "java.lang.Integer.intValue()" because the return value of "cn.hutool.json.JSONObject.getInt(Object)" is null',
      );
    }
    let audit: number;
    switch (code) {
      case 1:
        audit = SmsAuditStatus.CHECKING;
        break;
      case 0:
        audit = SmsAuditStatus.SUCCESS;
        break;
      case -1:
        audit = SmsAuditStatus.FAIL;
        break;
      default:
        throw illegalArgument(`未知审核状态(${code})`);
    }
    const reason = requiredText(statusResult, 'ReviewReply');
    return { id: apiTemplateId, content, auditStatus: audit, auditReason: reason };
  }

  /** TencentSmsClient#request（TC3-HMAC-SHA256）。 */
  private request(action: string, payload: string): Promise<HValue> {
    const now = this.base.now();
    const date = utcDate(now);
    const timestamp = String(Math.floor(now / 1000));
    const canonicalHeaders = `content-type:application/json; charset=utf-8\nhost:${TENCENT_HOST}\nx-tc-action:${action.toLowerCase()}\n`;
    const signedHeaders = 'content-type;host;x-tc-action';
    const canonicalRequest = `POST\n/\n\n${canonicalHeaders}\n${signedHeaders}\n${sha256Hex(payload)}`;
    const credentialScope = `${date}/sms/tc3_request`;
    const stringToSign = `TC3-HMAC-SHA256\n${timestamp}\n${credentialScope}\n${sha256Hex(canonicalRequest)}`;
    const secretDate = hmacSha256(`TC3${this.base.apiSecret}`, date);
    const secretService = hmacSha256(secretDate, 'sms');
    const secretSigning = hmacSha256(secretService, 'tc3_request');
    const signature = hmacSha256(secretSigning, stringToSign).toString('hex');
    const headers: Header[] = [
      ['Content-Type', 'application/json; charset=utf-8'],
      ['X-TC-Action', action],
      ['X-TC-Timestamp', timestamp],
      ['X-TC-Version', TENCENT_VERSION],
      ['X-TC-Region', TENCENT_REGION],
      ['Authorization', `TC3-HMAC-SHA256 Credential=${this.secretId}/${credentialScope}, SignedHeaders=${signedHeaders}, Signature=${signature}`],
    ];
    return this.base.requestObject('POST', `https://${TENCENT_HOST}`, TENCENT_HOST, headers, payload);
  }
}

// ========== 华为云 ==========

const HUAWEI_URL = 'https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1';
const HUAWEI_HOST = 'smsapi.cn-north-4.myhuaweicloud.com:443';
const HUAWEI_SIGNED_HEADERS = 'content-type;host;x-sdk-date';

/** HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &）都不写。 */
function appendToBody(key: string, value: string | null): string {
  return value === null || value === '' ? '' : key + javaUrlEncode(value);
}

class HuaweiClient implements SmsClient {
  constructor(
    private readonly base: Base,
    readonly accessKey: string,
    readonly sender: string,
  ) {}

  async sendSms(logId: bigint, mobile: string, apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult> {
    const paras = `[${params.map((param) => quoteJson(param.value.toJavaString())).join(',')}]`;
    const body =
      appendToBody('from=', this.sender) +
      appendToBody('&to=', mobile) +
      appendToBody('&templateId=', apiTemplateId) +
      appendToBody('&templateParas=', paras) +
      appendToBody('&statusCallback=', this.base.callbackUrl) +
      appendToBody('&extend=', logId.toString());
    const response = await this.request('/sms/batchSendSms/v1/', 'POST', body);

    const item = response.get('result');
    if (item === undefined) {
      // 例如说：密钥不正确
      return { success: false, apiCode: response.strOf('code'), apiMsg: response.strOf('description'), apiRequestId: null, serialNo: null };
    }
    const results = item.array();
    if (results === null) {
      throw nullPointer(
        'Cannot invoke "cn.hutool.json.JSONArray.getJSONObject(int)" because the return value of "cn.hutool.json.JSONObject.getJSONArray(String)" is null',
      );
    }
    const sendResult = results.objectAt(0);
    if (sendResult === null) {
      throw nullPointer('Cannot invoke "cn.hutool.json.JSONObject.getStr(Object)" because "sendResult" is null');
    }
    return {
      success: response.strOf('code') === '000000',
      serialNo: sendResult.strOf('smsMsgId'),
      apiCode: sendResult.strOf('status'),
      apiMsg: null,
      apiRequestId: null,
    };
  }

  /** HuaweiSmsClient#request（SDK-HMAC-SHA256）。签名用的 uri 末尾带 `/`，实际请求的地址不带（Java 现状）。 */
  private request(uri: string, method: 'POST', requestBody: string): Promise<HValue> {
    const sdkDate = utcCompact(this.base.now());
    const canonicalHeaders = `content-type:application/x-www-form-urlencoded\nhost:${HUAWEI_HOST}\nx-sdk-date:${sdkDate}\n`;
    const canonicalRequest = `${method}\n${uri}\n\n${canonicalHeaders}\n${HUAWEI_SIGNED_HEADERS}\n${sha256Hex(requestBody)}`;
    const stringToSign = `SDK-HMAC-SHA256\n${sdkDate}\n${sha256Hex(canonicalRequest)}`;
    const signature = hmacSha256(this.base.apiSecret, stringToSign).toString('hex');
    const headers: Header[] = [
      ['Content-Type', 'application/x-www-form-urlencoded'],
      ['X-Sdk-Date', sdkDate],
      ['Authorization', `SDK-HMAC-SHA256 Access=${this.accessKey}, SignedHeaders=${HUAWEI_SIGNED_HEADERS}, Signature=${signature}`],
    ];
    return this.base.requestObject(method, HUAWEI_URL, HUAWEI_HOST, headers, requestBody);
  }

  parseReceiveStatus(text: string): SmsReceiveResult[] {
    const params = hutoolDecodeParamMap(text);
    const status = params.get('status') ?? null;
    // 按 Java 的求值顺序：updateTime（Instant.parse）先于 extend（Long.valueOf）
    const updateTime = javaParseInstantUtc(params.get('updateTime'));
    const logId = javaParseInteger(params.get('extend'), 64);
    return [
      {
        success: status === 'DELIVRD',
        errorCode: status,
        errorMsg: params.get('statusDesc') ?? null,
        mobile: params.get('to') ?? null,
        // UTC 的墙上时间原样当作服务时区的 LocalDateTime（Java 现状）
        receiveTime: updateTime,
        serialNo: params.get('smsMsgId') ?? null,
        logId,
      },
    ];
  }

  /** 华为的模板查询与发送是两套密钥，Java 不请求渠道，只校验「模板编号 sender」的格式。 */
  getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null> {
    if (javaSplitSpaceLen(apiTemplateId) !== 2) {
      return Promise.reject(illegalArgument('格式不正确，需要满足：apiTemplateId sender'));
    }
    return Promise.resolve({ id: apiTemplateId, content: null, auditStatus: SmsAuditStatus.SUCCESS, auditReason: null });
  }
}

// ========== 七牛云 ==========

const QINIU_HOST = 'sms.qiniuapi.com';
const QINIU_URL = `https://${QINIU_HOST}`;

/**
 * 七牛发送请求的 JSON（Hutool JSONUtil.toJsonStr(LinkedHashMap)）。parameters 是 CollStreamUtil.toMap 得到的 HashMap，
 * Hutool 按它的遍历顺序写出，值为 null 的键不写。
 */
export function qiniuSendBody(apiTemplateId: string, mobile: string, logId: bigint, params: readonly KeyValue[]): string {
  const members: string[] = [];
  for (const entry of hashMapEntries(params)) {
    const value = fromJavaValue(entry.value);
    if (value.kind === 'null') {
      continue;
    }
    members.push(`${hutoolQuote(entry.key)}:${value.write(true)}`);
  }
  return `{"template_id":${hutoolQuote(apiTemplateId)},"mobile":${hutoolQuote(mobile)},"parameters":{${members.join(',')}},"seq":${hutoolQuote(logId.toString())}}`;
}

/** QiniuSmsClient#convertSmsTemplateAuditStatus。未知状态的文案沿用 Java 的 String.format("未知审核状态(%str)", status)。 */
function convertQiniuAuditStatus(status: string | null): number {
  if (status === null) {
    throw nullPointer('Cannot invoke "String.hashCode()" because "<local2>" is null');
  }
  switch (status) {
    case 'passed':
      return SmsAuditStatus.SUCCESS;
    case 'reviewing':
      return SmsAuditStatus.CHECKING;
    case 'rejected':
      return SmsAuditStatus.FAIL;
    default:
      throw illegalArgument(`未知审核状态(${status}tr)`);
  }
}

class QiniuClient implements SmsClient {
  constructor(private readonly base: Base) {}

  async sendSms(logId: bigint, mobile: string, apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult> {
    const response = await this.request('POST', '/v1/message/single', qiniuSendBody(apiTemplateId, mobile, logId, params));
    const failure = response.strOf('error');
    if (failure !== null && failure !== '') {
      return {
        success: false,
        apiCode: failure,
        apiRequestId: response.strOf('request_id'),
        apiMsg: response.strOf('message'),
        serialNo: null,
      };
    }
    return { success: response.containsKey('message_id'), serialNo: response.strOf('message_id'), apiCode: null, apiMsg: null, apiRequestId: null };
  }

  async getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null> {
    const response = await this.request('GET', `/v1/template/${apiTemplateId}`, null);
    const id = response.strOf('id');
    const content = response.strOf('template');
    const audit = convertQiniuAuditStatus(response.strOf('audit_status'));
    return { id, content, auditStatus: audit, auditReason: response.strOf('reject_reason') };
  }

  /** QiniuSmsClient#request：body 为 null 表示没有请求体（GET）。 */
  private request(method: 'GET' | 'POST', path: string, body: string | null): Promise<HValue> {
    const signDate = utcCompact(this.base.now());
    const headers: Header[] = [
      ['HOST', QINIU_HOST],
      ['Authorization', this.sign(method, path, body ?? '', signDate)],
      ['Content-Type', 'application/json'],
      ['X-Qiniu-Date', signDate],
    ];
    return this.base.requestObject(method, QINIU_URL + path, QINIU_HOST, headers, body);
  }

  /** QiniuSmsClient#getSignature：HMAC-SHA1 的 URL 安全 Base64（Hutool digestBase64(data, true) 不带填充）。 */
  private sign(method: string, path: string, body: string, signDate: string): string {
    const data = `${method.toUpperCase()} ${path}\nHost: ${QINIU_HOST}\nContent-Type: application/json\nX-Qiniu-Date: ${signDate}\n\n${body}`;
    return `Qiniu ${this.base.apiKey}:${createHmac('sha1', this.base.apiSecret).update(data, 'utf8').digest('base64url')}`;
  }

  parseReceiveStatus(text: string): SmsReceiveResult[] {
    const items = hutoolParseJson(text, false).arrayOf('items');
    if (items === null) {
      return [];
    }
    return items.items.map((element) => {
      const item = castItem(element);
      const state = item.strOf('status');
      // LocalDateTimeUtils.ofEpochSecond(statusObj.getLong("delivrd_at"))：null 拆箱抛 NullPointerException
      const delivered = item.get('delivrd_at')?.long() ?? null;
      if (delivered === null) {
        throw nullPointer(
          'Cannot invoke "java.lang.Long.longValue()" because the return value of "cn.hutool.json.JSONObject.getLong(Object)" is null',
        );
      }
      if (delivered < -31557014167219200n || delivered > 31556889864403199n) {
        throw new SmsJavaError('DateTimeException', 'Instant exceeds minimum or maximum instant');
      }
      return {
        success: state === 'DELIVRD',
        errorCode: null,
        errorMsg: state,
        mobile: item.strOf('mobile'),
        receiveTime: this.base.options.wallClock.wallOf(Number(delivered) * 1000),
        serialNo: item.strOf('message_id'),
        logId: item.get('seq')?.long() ?? null,
      };
    });
  }
}

// ========== 钉钉（调试） ==========

/** Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 null，其余是 Java 的 toString。 */
function mapGetStr(object: JavaValue, key: string): string | null {
  const item = object.get(key);
  return item.isNull ? null : item.toJavaString();
}

class DingTalkClient implements SmsClient {
  constructor(private readonly base: Base) {}

  async sendSms(logId: bigint, mobile: string, _apiTemplateId: string, params: readonly KeyValue[]): Promise<SmsSendResult> {
    // 请求地址：sign 不做 URL 编码，同 Java（String.format 直接拼接）
    const timestamp = this.base.now();
    const sign = hmacSha256(this.base.apiSecret, `${timestamp}\n${this.base.apiSecret}`).toString('base64');
    const url = `https://oapi.dingtalk.com/robot/send?access_token=${this.base.apiKey}&timestamp=${timestamp}&sign=${sign}`;

    // 内容：模板参数是 LinkedHashMap#toString
    const pairs = linkedMapEntries(params).map((entry) => `${entry.key}=${entry.value.toJavaString()}`);
    const content = `【模拟短信】\n手机号：${mobile}\n短信日志编号：${logId}\n模板参数：{${pairs.join(', ')}}`;
    // 请求体是 java.util.HashMap，Jackson 按它的遍历顺序写出
    const members: Record<string, string> = { msgtype: '"text"', text: `{"content":${quoteJson(content)}}` };
    const body = `{${javaHashMapOrder(['msgtype', 'text'])
      .map((key) => `${quoteJson(key)}:${members[key]}`)
      .join(',')}}`;

    const text = await this.base.roundTrip('POST', url, 'oapi.dingtalk.com', [['Content-Type', 'application/json;charset=UTF-8']], body);
    // JsonUtils.parseObject(text, Map.class)：空串为 null，其余必须是 JSON 对象（或字面量 null）
    let errorCode: string | null = null;
    let errorMsg: string | null = null;
    if (text !== '') {
      let response: JavaValue;
      try {
        response = parseJavaJson(text);
      } catch (error) {
        if (error instanceof JavaJsonSyntaxError || error instanceof JavaJsonLimitError) {
          throw new SmsChannelError(NOT_JSON);
        }
        throw error;
      }
      if (response.kind !== 'object' && response.kind !== 'null') {
        throw new SmsChannelError(NOT_JSON);
      }
      errorCode = mapGetStr(response, 'errcode');
      errorMsg = mapGetStr(response, 'errorMsg');
    }
    return { success: errorCode === '0', serialNo: this.base.uuid(), apiCode: errorCode, apiMsg: errorMsg, apiRequestId: null };
  }

  parseReceiveStatus(): SmsReceiveResult[] {
    throw new SmsJavaError('UnsupportedOperationException', '模拟短信客户端，暂时无需解析回调');
  }

  getSmsTemplate(apiTemplateId: string): Promise<SmsTemplateResult | null> {
    return Promise.resolve({ id: apiTemplateId, content: '', auditStatus: SmsAuditStatus.SUCCESS, auditReason: '' });
  }
}

/** 测试用：腾讯云、华为云客户端拆出的两段 apiKey。 */
export function combinedKeyParts(client: SmsClient): readonly [string, string] | null {
  if (client instanceof TencentClient) {
    return [client.secretId, client.sdkAppId];
  }
  if (client instanceof HuaweiClient) {
    return [client.accessKey, client.sender];
  }
  return null;
}

