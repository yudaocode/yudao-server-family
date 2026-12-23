/**
 * OAuth2 开放接口的业务流程（OAuth2OpenController 的方法体）：控制器只取参、调用这里、包装响应。
 */
import { Inject, Injectable } from '@nestjs/common';

import { exception0, GlobalErrorCodes } from '../../framework/common/exception/service-exception.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { ClientInfo } from '../../framework/web/web-context.js';
import type { OAuth2AccessToken } from '../entity/tables.js';
import { OAuth2ApproveService, unboxApproved } from './oauth2-approve.service.js';
import { OAuth2GrantService } from './oauth2-grant.service.js';
import {
  type OAuth2OpenAccessTokenRespVO,
  type OAuth2OpenAuthorizeInfoRespVO,
  type OAuth2OpenCheckTokenRespVO,
  openAccessTokenResp,
  openAuthorizeInfo,
  openCheckTokenResp,
} from './oauth2-open.dto.js';
import { OAuth2OpenClientService } from './oauth2-open-client.service.js';
import {
  buildAuthorizationCodeRedirectUri,
  buildImplicitRedirectUri,
  buildScopes,
  buildUnsuccessfulRedirect,
  parseJsonMap,
} from './oauth2-utils.js';

/** OAuth2GrantTypeEnum 的授权类型。 */
const GRANT_TYPES = ['password', 'authorization_code', 'implicit', 'client_credentials', 'refresh_token'] as const;
type GrantType = (typeof GRANT_TYPES)[number];

/** `Token` 接口的请求参数（均为 @RequestParam，除 grant_type 外可选）。 */
export interface TokenRequest {
  grantType: string;
  code: string | null;
  redirectUri: string | null;
  state: string | null;
  username: string | null;
  password: string | null;
  scope: string | null;
  refreshToken: string | null;
}

/** 申请授权接口的请求参数。 */
export interface AuthorizeRequest {
  responseType: string;
  clientId: string;
  scope: string | null;
  redirectUri: string;
  autoApprove: boolean;
  state: string | null;
}

const badRequest = (msg: string) => exception0(GlobalErrorCodes.BAD_REQUEST.code, msg);

/** OAuth2OpenController#obtainBasicAuthorization 的校验：取不到 client_id 与 client_secret 时报 400。 */
function requireBasic(basic: readonly [string, string] | null): readonly [string, string] {
  if (basic === null) {
    throw badRequest('client_id 或 client_secret 未正确传递');
  }
  return basic;
}

@Injectable()
export class OAuth2OpenService {
  constructor(
    @Inject(OAuth2GrantService) private readonly grants: OAuth2GrantService,
    @Inject(OAuth2OpenClientService) private readonly clients: OAuth2OpenClientService,
    @Inject(OAuth2ApproveService) private readonly approves: OAuth2ApproveService,
  ) {}

  /**
   * postAccessToken：先校验授权类型（未知报 400「未知授权类型(x)」，implicit 报 400），再校验客户端（密钥、授权类型、scope、
   * redirect_uri），最后按授权类型签发令牌。basic 为 null 表示请求没有带客户端凭据。
   */
  async postAccessToken(
    scope: TenantScope,
    client: ClientInfo,
    basic: readonly [string, string] | null,
    req: TokenRequest,
  ): Promise<OAuth2OpenAccessTokenRespVO> {
    const scopes = buildScopes(req.scope);
    const grantType = GRANT_TYPES.find((item) => item === req.grantType);
    if (grantType === undefined) {
      throw badRequest(`未知授权类型(${req.grantType})`);
    }
    if (grantType === 'implicit') {
      throw badRequest('Token 接口不支持 implicit 授权模式');
    }
    const [clientId, clientSecret] = requireBasic(basic);
    const valid = await this.clients.validOAuthClientFromCache(clientId, clientSecret, req.grantType, scopes, req.redirectUri);
    return openAccessTokenResp(await this.grant(scope, client, grantType, valid.clientId, scopes, req));
  }

  private grant(
    scope: TenantScope,
    client: ClientInfo,
    grantType: Exclude<GrantType, 'implicit'>,
    clientId: string,
    scopes: readonly string[],
    req: TokenRequest,
  ): Promise<OAuth2AccessToken> {
    switch (grantType) {
      case 'authorization_code':
        return this.grants.grantAuthorizationCodeForAccessToken(scope, client.operator, clientId, req.code, req.redirectUri, req.state);
      case 'password':
        return this.grants.grantPassword(scope, client, req.username, req.password, clientId, scopes);
      case 'client_credentials':
        return this.grants.grantClientCredentials(scope, client.operator, clientId, scopes);
      case 'refresh_token':
        return this.grants.grantRefreshToken(scope, client.operator, req.refreshToken, clientId);
    }
  }

  /** revokeToken：校验客户端（只校验密钥）后删除该客户端的访问令牌，令牌不存在或不属于该客户端为 false。 */
  async revokeToken(scope: TenantScope, operator: bigint | null, basic: readonly [string, string] | null, token: string): Promise<boolean> {
    const [clientId, clientSecret] = requireBasic(basic);
    const valid = await this.clients.validOAuthClientFromCache(clientId, clientSecret);
    return await this.grants.revokeToken(scope, operator, valid.clientId, token);
  }

  /** checkToken：校验客户端后校验访问令牌（不存在、已过期报 401）。 */
  async checkToken(basic: readonly [string, string] | null, token: string): Promise<OAuth2OpenCheckTokenRespVO> {
    const [clientId, clientSecret] = requireBasic(basic);
    await this.clients.validOAuthClientFromCache(clientId, clientSecret);
    return openCheckTokenResp(await this.grants.checkAccessToken(token));
  }

  /** GET authorize：客户端信息与用户已批准的 scope。 */
  async getAuthorizeInfo(scope: TenantScope, userId: bigint, clientId: string): Promise<OAuth2OpenAuthorizeInfoRespVO> {
    const client = await this.clients.validOAuthClientFromCache(clientId);
    const approves = await this.approves.getApproveList(scope, userId, UserType.ADMIN, clientId);
    return openAuthorizeInfo(client, approves);
  }

  /**
   * POST authorize（approveOrDeny）：返回重定向地址；自动授权无法通过时返回 null（前端不跳转）；用户拒绝时返回带
   * access_denied 的重定向地址。scope 是 `{"scope名": true/false}` 的 JSON 文本。
   */
  async approveOrDeny(scope: TenantScope, userId: bigint, req: AuthorizeRequest): Promise<string | null> {
    // JsonUtils.parseObject(scope, Map.class)：空串为 null，不是 JSON 对象按系统异常
    const parsed = parseJsonMap(req.scope);
    const entries: Array<[string, unknown]> = parsed === null ? [] : Object.entries(parsed);
    const keys = entries.map(([key]) => key);

    // 校验 response_type 是 code 或 token，再校验 redirect_uri 与 scope 在客户端范围内
    let grantType: 'authorization_code' | 'implicit';
    if (req.responseType === 'code') {
      grantType = 'authorization_code';
    } else if (req.responseType === 'token') {
      grantType = 'implicit';
    } else {
      throw badRequest('response_type 参数值只允许 code 和 token');
    }
    const client = await this.clients.validOAuthClientFromCache(req.clientId, null, grantType, keys, req.redirectUri);

    if (req.autoApprove) {
      // 场景一：无法自动授权通过则返回空地址，前端不跳转
      if (!(await this.approves.checkForPreApproval(scope, userId, userId, UserType.ADMIN, req.clientId, keys))) {
        return null;
      }
    } else if (!(await this.approves.updateAfterApproval(scope, userId, userId, UserType.ADMIN, req.clientId, entries))) {
      // 场景二：用户没有同意任何 scope，跳转到错误地址
      return buildUnsuccessfulRedirect(req.redirectUri, req.responseType, req.state, 'access_denied', 'User denied access');
    }

    // convertList(entrySet, getKey, getValue)：只保留值为 true 的 scope
    const approveScopes = entries.filter(([, value]) => unboxApproved(value)).map(([key]) => key);
    if (grantType === 'authorization_code') {
      const code = await this.grants.grantAuthorizationCodeForCode(
        scope,
        userId,
        userId,
        UserType.ADMIN,
        client.clientId,
        approveScopes,
        req.redirectUri,
        req.state,
      );
      return buildAuthorizationCodeRedirectUri(req.redirectUri, code, req.state);
    }
    const token = await this.grants.grantImplicit(scope, userId, userId, UserType.ADMIN, client.clientId, approveScopes);
    return buildImplicitRedirectUri(
      req.redirectUri,
      token.accessToken,
      req.state,
      token.expiresTime,
      approveScopes,
      parseJsonMap(client.additionalInformation),
    );
  }
}
