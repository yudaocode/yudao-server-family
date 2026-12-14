/** System 模块用到的 Java 枚举取值。 */

/** CommonStatusEnum。 */
export const CommonStatus = {
  ENABLE: 0,
  DISABLE: 1,
} as const;

/** LoginLogTypeEnum。 */
export const LoginLogType = {
  LOGIN_USERNAME: 100,
  LOGIN_SOCIAL: 101,
  LOGIN_MOBILE: 103,
  LOGIN_QRCODE: 105,
  LOGOUT_SELF: 200,
  LOGOUT_DELETE: 202,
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

/** RoleCodeEnum.TENANT_ADMIN。 */
export const ROLE_CODE_TENANT_ADMIN = 'tenant_admin';

/** DictTypeConstants。 */
export const DictTypes = {
  USER_SEX: 'system_user_sex',
  COMMON_STATUS: 'common_status',
} as const;

/** RoleTypeEnum。 */
export const RoleType = {
  SYSTEM: 1,
  CUSTOM: 2,
} as const;

/** OAuth2ClientConstants.CLIENT_ID_DEFAULT。 */
export const OAUTH2_CLIENT_ID_DEFAULT = 'default';

/** SocialTypeEnum 的取值（AuthLoginReqVO.socialType 的 @InEnum）。 */
export const SOCIAL_TYPES: readonly number[] = [10, 20, 30, 31, 32, 34, 40, 50, 60];

/** DataScopeEnum。 */
export const DataScope = {
  ALL: 1,
  DEPT_CUSTOM: 2,
  DEPT_ONLY: 3,
  DEPT_AND_CHILD: 4,
  SELF: 5,
} as const;

/** DeptDO.PARENT_ID_ROOT。 */
export const DEPT_PARENT_ID_ROOT = 0n;

/** 操作日志的业务类型（LogRecordConstants 的 *_TYPE）。 */
export const LogRecordType = {
  USER: 'SYSTEM 用户',
  ROLE: 'SYSTEM 角色',
} as const;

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
