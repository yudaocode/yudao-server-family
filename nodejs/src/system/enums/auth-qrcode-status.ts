/** AuthQrcodeStatusEnum：扫码登录的二维码状态。 */
export const AuthQrcodeStatus = {
  /** 等待手机确认。 */
  WAITING: 0,
  /** 手机已确认，等待电脑领取。 */
  CONFIRMED: 1,
} as const;
