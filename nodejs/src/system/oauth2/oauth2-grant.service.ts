/**
 * OAuth2 授予（OAuth2GrantServiceImpl）：隐式、授权码、密码、刷新、客户端模式的令牌签发与令牌撤销，另含
 * OAuth2TokenServiceImpl#getAccessToken、checkAccessToken 的查询（Node 的 OAuth2TokenService 只暴露 LoginUser 形式）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { exception, exception0, GlobalErrorCodes } from '../../framework/common/exception/service-exception.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { ClientInfo } from '../../framework/web/web-context.js';
import { AuthService } from '../auth/auth.service.js';
import type { OAuth2AccessToken } from '../entity/tables.js';
import { OAuth2CodeService } from './oauth2-code.service.js';
import { OAuth2OpenErrorCodes } from './oauth2-error-code.js';
import { GLOBAL_LOOKUP, OAuth2TokenRepository } from './oauth2-token.repository.js';
import { OAuth2TokenService } from './oauth2-token.service.js';
import { parseScopes } from './oauth2-utils.js';

const accessNotFound = () => exception0(GlobalErrorCodes.UNAUTHORIZED.code, '访问令牌不存在');
const accessExpired = () => exception0(GlobalErrorCodes.UNAUTHORIZED.code, '访问令牌已过期');

@Injectable()
export class OAuth2GrantService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(OAuth2TokenService) private readonly tokens: OAuth2TokenService,
    @Inject(OAuth2TokenRepository) private readonly tokenRepository: OAuth2TokenRepository,
    @Inject(OAuth2CodeService) private readonly codes: OAuth2CodeService,
    @Inject(AuthService) private readonly auth: AuthService,
  ) {}

  /** grantImplicit：直接签发访问令牌。 */
  grantImplicit(
    scope: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    scopes: readonly string[],
  ): Promise<OAuth2AccessToken> {
    return this.tokens.createAccessToken(scope, userId, userType, clientId, operator, scopes);
  }

  /** grantAuthorizationCodeForCode：签发授权码，返回授权码。 */
  grantAuthorizationCodeForCode(
    scope: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    scopes: readonly string[],
    redirectUri: string | null,
    state: string | null,
  ): Promise<string> {
    return this.codes.createAuthorizationCode(scope, operator, userId, userType, clientId, scopes, redirectUri, state);
  }

  /** grantAuthorizationCodeForAccessToken：消费授权码，校验 client_id、redirect_uri、state 一致后签发访问令牌。 */
  async grantAuthorizationCodeForAccessToken(
    scope: TenantScope,
    operator: bigint | null,
    clientId: string,
    code: string | null,
    redirectUri: string | null,
    state: string | null,
  ): Promise<OAuth2AccessToken> {
    const codeRow = await this.codes.consumeAuthorizationCode(scope, operator, code);
    if (clientId !== codeRow.clientId) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_GRANT_CLIENT_ID_MISMATCH);
    }
    if (redirectUri !== codeRow.redirectUri) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_GRANT_REDIRECT_URI_MISMATCH);
    }
    // 数据库的 state 缺省为空串，请求没有 state 时按空串比较
    if ((state ?? '') !== codeRow.state) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_GRANT_STATE_MISMATCH);
    }
    return this.tokens.createAccessToken(
      scope,
      codeRow.userId,
      codeRow.userType,
      codeRow.clientId,
      operator,
      parseScopes(codeRow.scopes),
    );
  }

  /**
   * grantPassword：账号密码认证（AdminAuthService#authenticate，失败记登录日志，成功不记）后签发令牌。username 缺省按空串认证
   * （Java 传 null，用户同样查不到）；password 缺省为 null，用户存在时按系统异常（Java BCryptPasswordEncoder 对 null 抛
   * IllegalArgumentException，GlobalExceptionHandler 没有单独处理，落到 defaultExceptionHandler 的 500）。
   */
  async grantPassword(
    scope: TenantScope,
    client: ClientInfo,
    username: string | null,
    password: string | null,
    clientId: string,
    scopes: readonly string[],
  ): Promise<OAuth2AccessToken> {
    const user = await this.auth.authenticate(scope, client, username ?? '', password);
    return this.tokens.createAccessToken(scope, user.id, UserType.ADMIN, clientId, client.operator, scopes);
  }

  /** grantRefreshToken。刷新令牌缺省按空串处理（Java 查不到同样报「无效的刷新令牌」）。 */
  grantRefreshToken(scope: TenantScope, operator: bigint | null, refreshToken: string | null, clientId: string): Promise<OAuth2AccessToken> {
    return this.tokens.refreshAccessToken(scope, refreshToken ?? '', clientId, operator);
  }

  /** grantClientCredentials：用户编号为 0 的管理员令牌（没有对应用户）。 */
  grantClientCredentials(
    scope: TenantScope,
    operator: bigint | null,
    clientId: string,
    scopes: readonly string[],
  ): Promise<OAuth2AccessToken> {
    return this.tokens.createAccessToken(scope, 0n, UserType.ADMIN, clientId, operator, scopes);
  }

  /**
   * revokeToken：先按令牌值查（访问令牌，查不到再按刷新令牌），令牌不存在或客户端不匹配返回 false；再删除访问令牌，
   * 删除到返回 true。令牌不属于请求租户时不删除（OAuth2TokenService#removeAccessToken 只在令牌所属租户内进行），返回 false。
   */
  async revokeToken(scope: TenantScope, operator: bigint | null, clientId: string, accessToken: string): Promise<boolean> {
    const found = await this.getAccessToken(accessToken);
    if (found === null || found.clientId !== clientId) {
      return false;
    }
    return (await this.tokens.removeAccessToken(scope, accessToken, operator)) !== null;
  }

  /**
   * OAuth2TokenServiceImpl#getAccessToken：按访问令牌全局查找，查不到时按刷新令牌查（刷新令牌未过期时按访问令牌的形式返回，
   * accessToken 为刷新令牌的值；用户信息不构建，仅用于撤销与校验接口）。不判断过期。
   */
  async getAccessToken(token: string): Promise<OAuth2AccessToken | null> {
    const manager = this.dataSource.manager;
    const found = await this.tokenRepository.selectAccessToken(manager, GLOBAL_LOOKUP, token);
    if (found !== null) {
      return found;
    }
    const refresh = await this.tokenRepository.selectRefreshToken(manager, GLOBAL_LOOKUP, token, false);
    if (refresh !== null && Date.now() <= refresh.expiresTime.getTime()) {
      return {
        id: refresh.id,
        userId: refresh.userId,
        userType: refresh.userType,
        userInfo: '{}',
        accessToken: refresh.refreshToken,
        refreshToken: refresh.refreshToken,
        clientId: refresh.clientId,
        scopes: refresh.scopes,
        expiresTime: refresh.expiresTime,
        tenantId: refresh.tenantId,
      };
    }
    return null;
  }

  /** OAuth2TokenServiceImpl#checkAccessToken：令牌不存在或已过期报 401。 */
  async checkAccessToken(token: string): Promise<OAuth2AccessToken> {
    const found = await this.getAccessToken(token);
    if (found === null) {
      throw accessNotFound();
    }
    if (Date.now() > found.expiresTime.getTime()) {
      throw accessExpired();
    }
    return found;
  }
}
