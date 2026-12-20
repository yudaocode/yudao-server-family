/** 调试用的钉钉短信客户端，对应 Java DebugDingTalkSmsClient。 */
import { javaHashMapOrder } from '../../../framework/apilog/params.js';
import { quoteJson } from '../../../framework/apilog/json.js';
import { JavaJsonLimitError, JavaJsonSyntaxError, type JavaValue, parseJavaJson } from '../../../framework/common/util/json/json-value.js';
import { SmsTemplateAuditStatus } from '../../enums/sms-template-audit-status.js';
import { type KeyValue, linkedMapEntries, SmsJavaError } from '../hutool.js';
import { type Base, hmacSha256, NOT_JSON, SmsChannelError, type SmsClient, type SmsReceiveResult, type SmsSendResult, type SmsTemplateResult } from './sms-client.js';

/** Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 null，其余是 Java 的 toString。 */
function mapGetStr(object: JavaValue, key: string): string | null {
  const item = object.get(key);
  return item.isNull ? null : item.toJavaString();
}

export class DingTalkClient implements SmsClient {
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
    return Promise.resolve({ id: apiTemplateId, content: '', auditStatus: SmsTemplateAuditStatus.SUCCESS, auditReason: '' });
  }
}
