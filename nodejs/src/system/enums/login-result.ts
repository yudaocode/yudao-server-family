/** LoginResultEnum：登录结果。 */
export const LoginResult = {
  /** 成功。 */
  SUCCESS: 0,
  /** 账号或密码不正确。 */
  BAD_CREDENTIALS: 10,
  /** 用户被禁用。 */
  USER_DISABLED: 20,
  /** 图片验证码不存在。 */
  CAPTCHA_NOT_FOUND: 30,
  /** 图片验证码不正确。 */
  CAPTCHA_CODE_ERROR: 31,
} as const;
