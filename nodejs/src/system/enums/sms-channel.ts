/** SmsChannelEnum：短信渠道的编码。取值即渠道配置的合法编码，不要加入未实现的渠道。 */
export const SmsChannelCode = {
  /** 调试（钉钉）。 */
  DEBUG_DING_TALK: 'DEBUG_DING_TALK',
  /** 阿里云。 */
  ALIYUN: 'ALIYUN',
  /** 腾讯云。 */
  TENCENT: 'TENCENT',
  /** 华为云。 */
  HUAWEI: 'HUAWEI',
  /** 七牛云。 */
  QINIU: 'QINIU',
} as const;
