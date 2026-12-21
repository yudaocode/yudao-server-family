import { SystemError } from '../../framework/common/exception/service-exception.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import type { OAuth2AccessToken } from '../entity/tables.js';
import type { OAuth2ApproveRow } from './oauth2-approve.repository.js';
import type { OAuth2ValidClient } from './oauth2-open-client.service.js';
import { buildScopeStr, getExpiresIn, parseScopes, TOKEN_TYPE_BEARER } from './oauth2-utils.js';

/** OAuth2OpenAccessTokenRespVO（字段名与顺序同 Java，`@JsonProperty` 蛇形）。 */
export interface OAuth2OpenAccessTokenRespVO {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: bigint;
  scope: string | null;
}

/** OAuth2OpenCheckTokenRespVO。 */
export interface OAuth2OpenCheckTokenRespVO {
  user_id: bigint;
  user_type: number;
  tenant_id: bigint;
  client_id: string;
  scopes: Array<string | null> | null;
  access_token: string;
  exp: bigint;
}

/** KeyValue<String, Boolean>：JSON 为 {key, value}。 */
export interface OAuth2ScopeKeyValue {
  key: string | null;
  value: boolean;
}

/** OAuth2OpenAuthorizeInfoRespVO。 */
export interface OAuth2OpenAuthorizeInfoRespVO {
  client: { name: string; logo: string };
  scopes: OAuth2ScopeKeyValue[];
}

/** OAuth2OpenConvert#convert(OAuth2AccessTokenDO)：scope 为 scopes 用空格连接（scopes 为 NULL 时为 null）。 */
export function openAccessTokenResp(token: OAuth2AccessToken): OAuth2OpenAccessTokenRespVO {
  return {
    access_token: token.accessToken,
    refresh_token: token.refreshToken,
    token_type: TOKEN_TYPE_BEARER,
    expires_in: getExpiresIn(token.expiresTime),
    scope: buildScopeStr(parseScopes(token.scopes)),
  };
}

/** OAuth2OpenConvert#convert2：user_type 固定为管理员，exp 为过期时间的秒级时间戳。 */
export function openCheckTokenResp(token: OAuth2AccessToken): OAuth2OpenCheckTokenRespVO {
  return {
    user_id: token.userId,
    user_type: UserType.ADMIN,
    tenant_id: token.tenantId,
    client_id: token.clientId,
    scopes: parseScopes(token.scopes),
    access_token: token.accessToken,
    exp: BigInt(Math.floor(token.expiresTime.getTime() / 1000)),
  };
}

/**
 * OAuth2OpenConvert#convert(client, approves)：按客户端 scopes 的顺序给出是否已批准，没有批准记录为 false；
 * 同一 scope 有多条批准记录时取第一条。客户端的 scopes 为 NULL 时 Java 抛 NullPointerException（系统异常）。
 */
export function openAuthorizeInfo(client: OAuth2ValidClient, approves: readonly OAuth2ApproveRow[]): OAuth2OpenAuthorizeInfoRespVO {
  if (client.scopes === null) {
    throw new SystemError('OAuth2 客户端的 scopes 为 NULL');
  }
  const approveMap = new Map<string, boolean>();
  for (const approve of approves) {
    if (!approveMap.has(approve.scope)) {
      approveMap.set(approve.scope, approve.approved);
    }
  }
  return {
    client: { name: client.name, logo: client.logo },
    scopes: client.scopes.map((scope) => ({ key: scope, value: scope === null ? false : (approveMap.get(scope) ?? false) })),
  };
}
