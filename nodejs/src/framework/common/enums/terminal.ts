/** TerminalEnum：终端。 */
export const Terminal = {
  /** 未知，解析不到终端时使用。 */
  UNKNOWN: 0,
  /** 微信小程序。 */
  WECHAT_MINI_PROGRAM: 10,
  /** 微信公众号。 */
  WECHAT_WAP: 11,
  /** H5 网页。 */
  H5: 20,
  /** 手机 App。 */
  APP: 31,
} as const;
