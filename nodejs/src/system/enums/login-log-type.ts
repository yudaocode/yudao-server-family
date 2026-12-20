/** LoginLogTypeEnum：登录日志的类型。 */
export const LoginLogType = {
  /** 使用账号登录。 */
  LOGIN_USERNAME: 100,
  /** 使用社交登录。 */
  LOGIN_SOCIAL: 101,
  /** 使用手机登陆。 */
  LOGIN_MOBILE: 103,
  /** 使用短信登陆。 */
  LOGIN_SMS: 104,
  /** 使用扫码登录。 */
  LOGIN_QRCODE: 105,
  /** 自己主动登出。 */
  LOGOUT_SELF: 200,
  /** 强制退出。 */
  LOGOUT_DELETE: 202,
} as const;
