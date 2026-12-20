/** 按渠道编码创建短信客户端，对应 Java SmsClientFactoryImpl#createSmsClient。 */
import { randomUUID } from 'node:crypto';

import { javaTrim } from '../../../framework/common/util/string/string.js';
import { SmsChannelCode } from '../../enums/sms-channel.js';
import { nodeTransport } from '../../social/provider/client.js';
import { illegalArgument, javaSplitSpaceLen, subAfterLastSpace, subBeforeLastSpace } from '../hutool.js';
import { Base, type SmsChannelProperties, type SmsClient, type SmsClientOptions } from './sms-client.js';
import { AliyunClient } from './aliyun-sms-client.js';
import { DingTalkClient } from './debug-ding-talk-sms-client.js';
import { HuaweiClient } from './huawei-sms-client.js';
import { QiniuClient } from './qiniu-sms-client.js';
import { TencentClient } from './tencent-sms-client.js';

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
