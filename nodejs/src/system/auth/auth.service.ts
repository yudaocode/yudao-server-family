/**
 * 管理端认证（AdminAuthServiceImpl）。登录流程不在事务里：每一步的登录日志立即落库，后续失败也保留（与 Java 一致）。
 *
 * 账号密码登录带 socialType 时，密码通过后绑定社交用户；可取用同一 code、state 的社交登录留下的接续记录（nodejs/AGENTS.md
 * 「社交登录」）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { CaptchaEngine } from '../../framework/captcha/captcha-engine.js';
import { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { transaction } from '../../framework/db/database.js';
import { exception, invalidParam, SystemError } from '../../framework/common/exception/service-exception.js';
import { getLogger } from '../../framework/config/logger.js';
import type { OperateLogRecord, OperateLogRequest } from '../../framework/operatelog/operate-log.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { ClientInfo } from '../../framework/web/web-context.js';
import type { AdminUser, Menu, OAuth2AccessToken } from '../entity/tables.js';
import { LoginLogType, LoginResult, MenuType, OAUTH2_CLIENT_ID_DEFAULT, SmsScene } from '../enums/index.js';
import { MENU_ID_ROOT } from '../entity/tables.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { LoginLogService } from '../logger/login-log.service.js';
import { OAuth2TokenService } from '../oauth2/oauth2-token.service.js';
import { enableRoles, filterDisableMenus, PermissionService } from '../grant/permission.service.js';
import type { AuthSocialLoginReqVO } from '../social/social.dto.js';
import { SmsCodeService } from '../sms/code/sms-code.service.js';
import { BindPurpose, SocialService } from '../social/social.service.js';
import { AdminUserService } from '../user/admin-user.service.js';
import { UserService } from '../user/user.service.js';
import { AuthQrcodeService } from './auth-qrcode.service.js';
import type {
  AuthLoginReqVO,
  AuthLoginRespVO,
  AuthPermissionInfoRespVO,
  AuthQrcodePollReqVO,
  AuthQrcodePollRespVO,
  AuthRegisterReqVO,
  AuthResetPasswordReqVO,
  AuthSmsLoginReqVO,
  AuthSmsSendReqVO,
  MenuVO,
} from './auth.dto.js';

const logger = getLogger('auth');

/** 认证服务的配置：yudao.captcha.enable。 */
export const CAPTCHA_ENABLE = Symbol('CAPTCHA_ENABLE');

@Injectable()
export class AuthService {
  constructor(
    @Inject(UserService) private readonly users: UserService,
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(LoginLogService) private readonly loginLogs: LoginLogService,
    @Inject(PermissionService) private readonly permissions: PermissionService,
    @Inject(CaptchaEngine) private readonly captcha: CaptchaEngine,
    @Inject(CAPTCHA_ENABLE) private readonly captchaEnable: boolean,
    @Inject(SocialService) private readonly social: SocialService,
    @Inject(SmsCodeService) private readonly smsCodes: SmsCodeService,
    @Inject(AdminUserService) private readonly adminUsers: AdminUserService,
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(AuthQrcodeService) private readonly qrcodes: AuthQrcodeService,
  ) {}

  private async createLoginLog(
    scope: TenantScope,
    client: ClientInfo,
    userId: bigint | null,
    userType: number,
    username: string,
    logType: number,
    result: number,
  ): Promise<void> {
    await this.loginLogs.createLoginLog(scope, {
      logType,
      userId,
      userType,
      username,
      result,
      userIp: client.ip,
      userAgent: client.userAgent,
      operator: client.operator,
    });
    // 登出日志（AdminAuthServiceImpl#createLogoutLog）不更新最后登录信息
    const logout = logType === LoginLogType.LOGOUT_SELF || logType === LoginLogType.LOGOUT_DELETE;
    if (userId !== null && result === LoginResult.SUCCESS && !logout) {
      await this.users.updateUserLogin(scope, userId, client.ip, client.operator);
    }
  }

  /** AdminAuthServiceImpl#login：验证码 → 账号密码 → 状态 → 记录日志并创建令牌。 */
  async login(scope: TenantScope, client: ClientInfo, req: AuthLoginReqVO): Promise<AuthLoginRespVO> {
    // 字段校验已保证 username、password 非空
    const username = req.username ?? '';
    const password = req.password ?? '';
    await this.validateCaptcha(scope, client, req.captchaVerification, username);
    const found = await this.authenticate(scope, client, username, password);
    if (req.socialType !== null) {
      // 字段校验已保证 socialCode、socialState 非空
      await this.social.bindSocialUser(
        scope,
        found.id,
        UserType.ADMIN,
        req.socialType,
        req.socialCode ?? '',
        req.socialState ?? '',
        client.operator,
        BindPurpose.FOR_LOGIN,
      );
    }
    return this.createTokenAfterLoginSuccess(scope, client, found, username, LoginLogType.LOGIN_USERNAME);
  }

  /** AdminAuthServiceImpl 经 SocialClientService#getAuthorizeUrl：管理员类型的社交客户端。 */
  socialAuthorizeUrl(scope: TenantScope, socialType: number, redirectUri: string): Promise<string> {
    return this.social.getAuthorizeUrl(scope, socialType, UserType.ADMIN, redirectUri);
  }

  /**
   * AdminAuthServiceImpl#socialLogin：授权码换取社交用户 → 绑定的管理员（没有绑定报 1_002_000_005）→ 用户存在 → 状态 →
   * 记录登录日志（101，账号为用户名）并创建令牌。
   */
  async socialLogin(scope: TenantScope, client: ClientInfo, req: AuthSocialLoginReqVO): Promise<AuthLoginRespVO> {
    // 字段校验已保证 type、code、state 非空
    const userId = await this.social.getSocialUserByCode(scope, UserType.ADMIN, req.type ?? 0, req.code ?? '', req.state ?? '');
    if (userId === null) {
      throw exception(ErrorCodes.AUTH_THIRD_LOGIN_NOT_BIND);
    }
    const found = await this.users.getUser(scope, userId);
    if (found === null) {
      throw exception(ErrorCodes.USER_NOT_EXISTS);
    }
    return this.createTokenAfterLoginSuccess(scope, client, found, found.username, LoginLogType.LOGIN_SOCIAL);
  }

  /**
   * AdminAuthServiceImpl#sendSmsCode：找回密码场景先做图形验证码校验（关闭验证码时跳过），再校验手机号对应的用户存在，然后
   * 发送验证码。
   */
  async sendSmsCode(scope: TenantScope, client: ClientInfo, req: AuthSmsSendReqVO): Promise<void> {
    // 字段校验已保证 mobile、scene 非空
    const mobile = req.mobile ?? '';
    const scene = req.scene ?? 0;
    if (scene === SmsScene.ADMIN_MEMBER_RESET_PASSWORD && this.captchaEnable) {
      if (req.captchaVerification === null || req.captchaVerification === '') {
        throw invalidParam('验证码不能为空');
      }
      const result = await this.captcha.verification(req.captchaVerification);
      if (!result.passed) {
        throw exception(ErrorCodes.AUTH_REGISTER_CAPTCHA_CODE_ERROR, result.message);
      }
    }
    if ((await this.users.getUserByMobile(scope, mobile)) === null) {
      throw exception(ErrorCodes.AUTH_MOBILE_NOT_EXISTS);
    }
    await this.smsCodes.sendSmsCode(scope, client.operator, mobile, scene, client.ip);
  }

  /**
   * AdminAuthServiceImpl#smsLogin：使用验证码（不在事务里）→ 按手机号取用户（不存在报 1_002_003_003）→ 记录登录日志
   * （类型 103，账号为手机号）并创建令牌。
   */
  async smsLogin(scope: TenantScope, client: ClientInfo, req: AuthSmsLoginReqVO): Promise<AuthLoginRespVO> {
    const mobile = req.mobile ?? '';
    await this.smsCodes.useSmsCode(scope, client.operator, mobile, req.code ?? '', SmsScene.ADMIN_MEMBER_LOGIN, client.ip);
    const found = await this.users.getUserByMobile(scope, mobile);
    if (found === null) {
      throw exception(ErrorCodes.USER_NOT_EXISTS);
    }
    return this.createTokenAfterLoginSuccess(scope, client, found, mobile, LoginLogType.LOGIN_MOBILE);
  }

  /**
   * AdminAuthServiceImpl#resetPassword（@Transactional）：按手机号取用户（不存在报 1_002_003_010）→ 使用验证码 → 更新密码，
   * 三步在同一事务里；改密码失败时验证码不被消费。已有的令牌不吊销（同 Java）。请求带有效令牌时提交后写「重置用户密码」
   * 操作日志，匿名时不写。
   */
  async resetPassword(scope: TenantScope, client: ClientInfo, op: OperateLogRequest, req: AuthResetPasswordReqVO): Promise<void> {
    const mobile = req.mobile ?? '';
    const record = await transaction(this.dataSource, async (manager): Promise<OperateLogRecord | null> => {
      const found = await this.users.getUserByMobile(scope, mobile, manager);
      if (found === null) {
        throw exception(ErrorCodes.USER_MOBILE_NOT_EXISTS);
      }
      await this.smsCodes.useSmsCode(
        scope,
        client.operator,
        mobile,
        req.code ?? '',
        SmsScene.ADMIN_MEMBER_RESET_PASSWORD,
        client.ip,
        manager,
      );
      // 免登录接口没有登录用户，数据权限规则不生效
      return this.adminUsers.updateUserPasswordTx(manager, op, scope, DataPermissionScope.ignore('找回密码'), found.id, req.password ?? '');
    });
    await this.adminUsers.dispatchLog(scope, op, record);
  }

  /**
   * AdminAuthServiceImpl#register：图形验证码（不通过报 1_002_000_008，不写登录日志）→ 注册用户 → 记录登录日志
   * （类型 100，账号为请求的账号）并创建令牌。
   */
  async register(ts: TenantScope, ds: DataPermissionScope, client: ClientInfo, req: AuthRegisterReqVO): Promise<AuthLoginRespVO> {
    await this.validateRegisterCaptcha(req.captchaVerification);
    // 字段校验已保证 username、nickname、password 非空
    const username = req.username ?? '';
    const created = await this.adminUsers.registerUser(ts, ds, client.operator, username, req.nickname ?? '', req.password ?? '');
    return this.createTokenAfterLoginSuccess(ts, client, created, username, LoginLogType.LOGIN_USERNAME);
  }

  /** AdminAuthServiceImpl#validateCaptcha(AuthRegisterReqVO)：关闭验证码时跳过；开启时先按 CodeEnableGroup 校验非空。 */
  private async validateRegisterCaptcha(captchaVerification: string | null): Promise<void> {
    if (!this.captchaEnable) {
      return;
    }
    if (captchaVerification === null || captchaVerification === '') {
      throw invalidParam('验证码不能为空');
    }
    const result = await this.captcha.verification(captchaVerification);
    if (!result.passed) {
      throw exception(ErrorCodes.AUTH_REGISTER_CAPTCHA_CODE_ERROR, result.message);
    }
  }

  /**
   * AdminAuthServiceImpl#qrcodeLogin（@DataPermission(enable = false)）：等待确认时只返回状态；已确认时二维码随领取删除，
   * 用户不存在报 1_002_003_003，否则记录登录日志（类型 105，账号为用户的账号）并创建令牌。
   */
  async qrcodeLogin(scope: TenantScope, client: ClientInfo, req: AuthQrcodePollReqVO): Promise<AuthQrcodePollRespVO> {
    // 字段校验已保证 qrcodeId、secret 非空
    const polled = await this.qrcodes.pollAuthQrcode(scope, req.qrcodeId ?? '', req.secret ?? '');
    if (polled.userId === null) {
      return { status: polled.status, login: null };
    }
    const found = await this.users.getUser(scope, polled.userId);
    if (found === null) {
      throw exception(ErrorCodes.USER_NOT_EXISTS);
    }
    const login = await this.createTokenAfterLoginSuccess(scope, client, found, found.username, LoginLogType.LOGIN_QRCODE);
    return { status: polled.status, login };
  }

  /** 开启验证码时先按 CodeEnableGroup 校验非空，再做二次校验；不通过时记 CAPTCHA_CODE_ERROR 日志。 */
  private async validateCaptcha(
    scope: TenantScope,
    client: ClientInfo,
    captchaVerification: string | null,
    username: string,
  ): Promise<void> {
    if (!this.captchaEnable) {
      return;
    }
    if (captchaVerification === null || captchaVerification === '') {
      throw invalidParam('验证码不能为空');
    }
    const result = await this.captcha.verification(captchaVerification);
    if (result.passed) {
      return;
    }
    await this.createLoginLog(
      scope,
      client,
      null,
      UserType.ADMIN,
      username,
      LoginLogType.LOGIN_USERNAME,
      LoginResult.CAPTCHA_CODE_ERROR,
    );
    throw exception(ErrorCodes.AUTH_LOGIN_CAPTCHA_CODE_ERROR, result.message);
  }

  /**
   * AdminAuthServiceImpl#authenticate（OAuth2 password 授权同样调用）。password 为 null 只会来自 OAuth2 password 授权的缺省参数：
   * 用户存在时 BCryptPasswordEncoder#matches(null, …) 抛 IllegalArgumentException，Java 按系统异常（500）。
   */
  async authenticate(scope: TenantScope, client: ClientInfo, username: string, password: string | null): Promise<AdminUser> {
    const found = await this.users.getUserByUsername(scope, username);
    if (found === null) {
      await this.createLoginLog(
        scope,
        client,
        null,
        UserType.ADMIN,
        username,
        LoginLogType.LOGIN_USERNAME,
        LoginResult.BAD_CREDENTIALS,
      );
      throw exception(ErrorCodes.AUTH_LOGIN_BAD_CREDENTIALS);
    }
    if (password === null) {
      throw new SystemError('rawPassword cannot be null');
    }
    if (!(await this.users.isPasswordMatch(password, found.password))) {
      await this.createLoginLog(
        scope,
        client,
        found.id,
        UserType.ADMIN,
        username,
        LoginLogType.LOGIN_USERNAME,
        LoginResult.BAD_CREDENTIALS,
      );
      throw exception(ErrorCodes.AUTH_LOGIN_BAD_CREDENTIALS);
    }
    await this.validateUserStatus(scope, client, found, username, LoginLogType.LOGIN_USERNAME);
    return found;
  }

  private async validateUserStatus(
    scope: TenantScope,
    client: ClientInfo,
    found: AdminUser,
    username: string,
    logType: number,
  ): Promise<void> {
    if (found.status !== CommonStatus.DISABLE) {
      return;
    }
    await this.createLoginLog(scope, client, found.id, UserType.ADMIN, username, logType, LoginResult.USER_DISABLED);
    throw exception(ErrorCodes.AUTH_LOGIN_USER_DISABLED);
  }

  private async createTokenAfterLoginSuccess(
    scope: TenantScope,
    client: ClientInfo,
    found: AdminUser,
    username: string,
    logType: number,
  ): Promise<AuthLoginRespVO> {
    await this.validateUserStatus(scope, client, found, username, logType);
    await this.createLoginLog(scope, client, found.id, UserType.ADMIN, username, logType, LoginResult.SUCCESS);
    const created = await this.tokens.createAccessToken(
      scope,
      found.id,
      UserType.ADMIN,
      OAUTH2_CLIENT_ID_DEFAULT,
      client.operator,
    );
    return loginResp(created);
  }

  /** AdminAuthServiceImpl#refreshToken；请求带有效访问令牌时，新令牌的审计字段记该用户。 */
  async refreshToken(scope: TenantScope, client: ClientInfo, refreshToken: string): Promise<AuthLoginRespVO> {
    const created = await this.tokens.refreshAccessToken(scope, refreshToken, OAUTH2_CLIENT_ID_DEFAULT, client.operator);
    return loginResp(created);
  }

  /**
   * AdminAuthServiceImpl#logout(token, logType)：令牌不存在时什么都不做；删除成功后记录登出日志。主动登出为 LOGOUT_SELF，
   * 管理端删除令牌为 LOGOUT_DELETE。
   */
  async logout(
    scope: TenantScope,
    client: ClientInfo,
    accessToken: string,
    logType: number = LoginLogType.LOGOUT_SELF,
  ): Promise<void> {
    const removed = await this.tokens.removeAccessToken(scope, accessToken, client.operator);
    if (removed === null) {
      return;
    }
    let username = '';
    if (removed.userType === UserType.ADMIN) {
      const found = await this.users.getUser(scope, removed.userId);
      if (found !== null) {
        username = found.username;
      }
    }
    await this.createLoginLog(
      scope,
      client,
      removed.userId,
      removed.userType,
      username,
      logType,
      LoginResult.SUCCESS,
    );
  }

  /** AuthController#getPermissionInfo（@DataPermission(enable = false)）。用户不存在时返回 null。 */
  async getPermissionInfo(scope: TenantScope, userId: bigint): Promise<AuthPermissionInfoRespVO | null> {
    const found = await this.users.getUser(scope, userId);
    if (found === null) {
      return null;
    }
    const result: AuthPermissionInfoRespVO = {
      user: {
        id: found.id,
        nickname: found.nickname,
        avatar: found.avatar,
        deptId: found.deptId,
        username: found.username,
        email: found.email,
      },
      roles: [],
      permissions: [],
      menus: [],
    };
    const roleIds = await this.permissions.getUserRoleIdListByUserId(scope, userId);
    if (roleIds.length === 0) {
      return result;
    }
    const roles = enableRoles(await this.permissions.getRoleList(scope, roleIds));
    const menuIds = await this.permissions.getRoleMenuListByRoleId(scope, roles);
    const menus = filterDisableMenus(await this.permissions.getMenuList(menuIds));
    result.roles = distinct(roles.map((role) => role.code));
    result.permissions = distinct(menus.map((menu) => menu.permission));
    result.menus = buildMenuTree(menus);
    return result;
  }
}

function loginResp(created: OAuth2AccessToken): AuthLoginRespVO {
  return {
    userId: created.userId,
    accessToken: created.accessToken,
    refreshToken: created.refreshToken,
    expiresTime: created.expiresTime,
  };
}

/** Java convertSet（HashSet，无序）：这里按首次出现顺序去重。 */
function distinct(values: readonly string[]): string[] {
  return [...new Set(values)];
}

/** AuthConvert#buildMenuTree：去掉按钮，按 sort 稳定排序，挂到父节点下；找不到父节点的丢弃。 */
export function buildMenuTree(source: readonly Menu[]): MenuVO[] {
  const menus = source.filter((menu) => menu.type !== MenuType.BUTTON).sort((a, b) => a.sort - b.sort);
  const ids = new Set(menus.map((menu) => menu.id));
  for (const menu of menus) {
    if (menu.parentId !== MENU_ID_ROOT && !ids.has(menu.parentId)) {
      logger.info({ id: String(menu.id), parentId: String(menu.parentId) }, '[buildRouterTree] 找不到父资源');
    }
  }
  const childrenOf = (parent: bigint, depth: number): MenuVO[] | null => {
    const result: MenuVO[] = [];
    for (const menu of menus) {
      if (menu.parentId !== parent || menu.id === parent) {
        continue;
      }
      result.push({
        id: menu.id,
        parentId: menu.parentId,
        name: menu.name,
        path: menu.path,
        component: menu.component,
        componentName: menu.componentName,
        icon: menu.icon,
        visible: menu.visible,
        keepAlive: menu.keepAlive,
        alwaysShow: menu.alwaysShow,
        children: depth < menus.length ? childrenOf(menu.id, depth + 1) : null,
      });
    }
    return result.length === 0 ? null : result;
  };
  return childrenOf(MENU_ID_ROOT, 0) ?? [];
}
