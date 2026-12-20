/** SmsSceneEnum：验证码发送场景对应的短信模板编码。 */
export const SMS_SCENE_TEMPLATE_CODES: ReadonlyMap<number, string> = new Map([
  [1, 'user-sms-login'],
  [2, 'user-update-mobile'],
  [3, 'user-update-password'],
  [4, 'user-reset-password'],
  [5, 'user-sms-register'],
  [21, 'admin-sms-login'],
  [22, 'admin-sms-register'],
  [23, 'admin-reset-password'],
]);

/** SmsSceneEnum 中管理端用到的场景。 */
export const SmsScene = {
  ADMIN_MEMBER_LOGIN: 21,
  ADMIN_MEMBER_RESET_PASSWORD: 23,
} as const;
