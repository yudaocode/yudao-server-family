/** 阿里云短信客户端，对应 Java AliyunSmsClient。 */
import { isBlank, javaTrim } from '../../../framework/common/util/string/string.js';
import { SmsTemplateAuditStatus } from '../../enums/sms-template-audit-status.js';
import { type HValue, illegalArgument, type KeyValue, linkedMapEntries, nullPointer, percentCode } from '../hutool.js';
import { type Base, type Header, hmacSha256, jacksonObjectJson, parseItemArray, sha256Hex, type SmsClient, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult, utcIso } from './sms-client.js';

const ALIYUN_URL = 'https://dysmsapi.aliyuncs.com';
const ALIYUN_HOST = 'dysmsapi.aliyuncs.com';
const ALIYUN_VERSION = '2017-05-25';

export class AliyunClient implements SmsClient {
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
        audit = SmsTemplateAuditStatus.CHECKING;
        break;
      case 1:
        audit = SmsTemplateAuditStatus.SUCCESS;
        break;
      case 2:
        audit = SmsTemplateAuditStatus.FAIL;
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
