/** 华为云短信客户端，对应 Java HuaweiSmsClient。 */
import { quoteJson } from '../../../framework/apilog/json.js';
import { javaUrlEncode } from '../../../framework/web/binding/params.js';
import { SmsTemplateAuditStatus } from '../../enums/sms-template-audit-status.js';
import { hutoolDecodeParamMap, type HValue, illegalArgument, javaParseInstantUtc, javaParseInteger, javaSplitSpaceLen, type KeyValue, nullPointer } from '../hutool.js';
import { type Base, type Header, hmacSha256, sha256Hex, type SmsClient, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult, utcCompact } from './sms-client.js';

const HUAWEI_URL = 'https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1';
const HUAWEI_HOST = 'smsapi.cn-north-4.myhuaweicloud.com:443';
const HUAWEI_SIGNED_HEADERS = 'content-type;host;x-sdk-date';

/** HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &）都不写。 */
function appendToBody(key: string, value: string | null): string {
  return value === null || value === '' ? '' : key + javaUrlEncode(value);
}

export class HuaweiClient implements SmsClient {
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
    return Promise.resolve({ id: apiTemplateId, content: null, auditStatus: SmsTemplateAuditStatus.SUCCESS, auditReason: null });
  }
}
