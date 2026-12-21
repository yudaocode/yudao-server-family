/**
 * OAuth2ClientServiceImpl#validOAuthClientFromCache：开放接口对客户端的完整校验（存在、启用、密钥、授权方式、授权范围、
 * 回调地址）。与 Java 的差异：Java 按 oauth_client 缓存，这里每次查库（nodejs/AGENTS.md 第 13 节）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { toStringListOrNull } from '../../framework/db/columns.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { ErrorCodes } from '../enums/error-code.js';
import { OAuth2ClientRepository, type OAuth2ClientRow } from './oauth2-client.repository.js';
import { OAuth2OpenErrorCodes } from './oauth2-error-code.js';
import { collContains, containsAll } from './oauth2-utils.js';

/** 校验通过的客户端：OAuth2ClientDO 里开放接口用到的字段，列表列已按 JacksonTypeHandler 读成列表。 */
export interface OAuth2ValidClient {
  id: bigint;
  clientId: string;
  name: string;
  logo: string;
  additionalInformation: string | null;
  redirectUris: Array<string | null> | null;
  authorizedGrantTypes: Array<string | null> | null;
  scopes: Array<string | null> | null;
  autoApproveScopes: Array<string | null> | null;
}

function toValid(row: OAuth2ClientRow): OAuth2ValidClient {
  return {
    id: row.id,
    clientId: row.clientId,
    name: row.name,
    logo: row.logo,
    additionalInformation: row.additionalInformation,
    redirectUris: toStringListOrNull(row.redirectUris),
    authorizedGrantTypes: toStringListOrNull(row.authorizedGrantTypes),
    scopes: toStringListOrNull(row.scopes),
    autoApproveScopes: toStringListOrNull(row.autoApproveScopes),
  };
}

@Injectable()
export class OAuth2OpenClientService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(OAuth2ClientRepository) private readonly repository: OAuth2ClientRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  /**
   * validOAuthClientFromCache(clientId, clientSecret, authorizedGrantType, scopes, redirectUri)：依次校验客户端存在、启用、
   * 密钥（clientSecret 非空时）、授权方式（非空时）、授权范围（scopes 非空时是客户端 scopes 的子集）、回调地址（非空时与
   * 注册的某一项完全一致）。传 undefined 或 null 表示不校验该项。
   */
  async validOAuthClientFromCache(
    clientId: string,
    clientSecret?: string | null,
    authorizedGrantType?: string | null,
    scopes?: readonly string[] | null,
    redirectUri?: string | null,
  ): Promise<OAuth2ValidClient> {
    const row = await this.repository.selectByClientId(this.dataSource.manager, this.clock, clientId);
    if (row === null) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_NOT_EXISTS);
    }
    if (row.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_DISABLE);
    }
    const client = toValid(row);
    if (clientSecret !== undefined && clientSecret !== null && clientSecret !== '' && row.secret !== clientSecret) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_CLIENT_CLIENT_SECRET_ERROR);
    }
    if (
      authorizedGrantType !== undefined &&
      authorizedGrantType !== null &&
      authorizedGrantType !== '' &&
      !collContains(client.authorizedGrantTypes, authorizedGrantType)
    ) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_CLIENT_AUTHORIZED_GRANT_TYPE_NOT_EXISTS);
    }
    if (scopes !== undefined && scopes !== null && scopes.length > 0 && !containsAll(client.scopes, scopes)) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_CLIENT_SCOPE_OVER);
    }
    // 回调地址必须与注册的完全一致，不做前缀匹配（RFC 9700 4.1.3）
    if (redirectUri !== undefined && redirectUri !== null && redirectUri !== '' && !collContains(client.redirectUris, redirectUri)) {
      throw exception(OAuth2OpenErrorCodes.OAUTH2_CLIENT_REDIRECT_URI_NOT_MATCH, redirectUri);
    }
    return client;
  }
}
