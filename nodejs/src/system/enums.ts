/** System 模块用到的 Java 枚举取值。 */

/** CommonStatusEnum。 */
export const CommonStatus = {
  ENABLE: 0,
  DISABLE: 1,
} as const;

/** LoginLogTypeEnum。 */
export const LoginLogType = {
  LOGIN_USERNAME: 100,
  LOGIN_MOBILE: 103,
  LOGOUT_SELF: 200,
} as const;

/** LoginResultEnum。 */
export const LoginResult = {
  SUCCESS: 0,
  BAD_CREDENTIALS: 10,
  USER_DISABLED: 20,
  CAPTCHA_CODE_ERROR: 31,
} as const;

/** MenuTypeEnum 与菜单根节点。 */
export const MenuType = {
  DIR: 1,
  MENU: 2,
  BUTTON: 3,
} as const;
export const MENU_ID_ROOT = 0n;

/** RoleCodeEnum.SUPER_ADMIN。 */
export const ROLE_CODE_SUPER_ADMIN = 'super_admin';

/** OAuth2ClientConstants.CLIENT_ID_DEFAULT。 */
export const OAUTH2_CLIENT_ID_DEFAULT = 'default';

/** SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。 */
export const SOCIAL_TYPES: readonly number[] = [10, 20, 30, 31, 32, 34, 40, 50, 60];
