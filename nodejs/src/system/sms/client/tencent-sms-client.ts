/** 腾讯云短信客户端，对应 Java TencentSmsClient。 */
import { SmsTemplateAuditStatus } from '../../enums/sms-template-audit-status.js';
import { hutoolQuote, type HValue, illegalArgument, javaParseInteger, type KeyValue, nullPointer } from '../hutool.js';
import { type Base, type Header, hmacSha256, parseItemArray, sha256Hex, type SmsClient, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult, utcDate } from './sms-client.js';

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

export class TencentClient implements SmsClient {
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
        audit = SmsTemplateAuditStatus.CHECKING;
        break;
      case 0:
        audit = SmsTemplateAuditStatus.SUCCESS;
        break;
      case -1:
        audit = SmsTemplateAuditStatus.FAIL;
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
