/** 七牛云短信客户端，对应 Java QiniuSmsClient。 */
import { createHmac } from 'node:crypto';

import { SmsTemplateAuditStatus } from '../../enums/sms-template-audit-status.js';
import { fromJavaValue, hashMapEntries, hutoolParseJson, hutoolQuote, type HValue, illegalArgument, type KeyValue, nullPointer, SmsJavaError } from '../hutool.js';
import { type Base, castItem, type Header, type SmsClient, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult, utcCompact } from './sms-client.js';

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
      return SmsTemplateAuditStatus.SUCCESS;
    case 'reviewing':
      return SmsTemplateAuditStatus.CHECKING;
    case 'rejected':
      return SmsTemplateAuditStatus.FAIL;
    default:
      throw illegalArgument(`未知审核状态(${status}tr)`);
  }
}

export class QiniuClient implements SmsClient {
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
