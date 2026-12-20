/** MailSendStatusEnum：邮件的发送状态。 */
export const MailSendStatus = {
  /** 初始化。 */
  INIT: 0,
  /** 发送成功。 */
  SUCCESS: 10,
  /** 发送失败。 */
  FAILURE: 20,
  /** 忽略，即不发送。 */
  IGNORE: 30,
} as const;
