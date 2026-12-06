/**
 * OAuth2 客户端（OAuth2ClientServiceImpl#validOAuthClientFromCache），本阶段只用到校验。
 * system_oauth2_client 没有 tenant_id 列。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { notDeleted } from '../../framework/db/columns.js';
import { exception } from '../../framework/exception/service-exception.js';
import { type OAuth2Client, Tables, toOAuth2Client } from '../entity/tables.js';
import { CommonStatus } from '../enums.js';
import { ErrorCodes } from '../error-code.js';

@Injectable()
export class OAuth2ClientService {
  constructor(@Inject(DataSource) private readonly dataSource: DataSource) {}

  /** 客户端存在且启用（不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传）。 */
  async validOAuthClient(clientId: string): Promise<OAuth2Client> {
    const query = this.dataSource
      .createQueryBuilder()
      .select([
        'c.client_id AS client_id',
        'c.status AS status',
        'c.access_token_validity_seconds AS access_token_validity_seconds',
        'c.refresh_token_validity_seconds AS refresh_token_validity_seconds',
      ])
      .from(Tables.OAUTH2_CLIENT, 'c')
      .where('c.client_id = :clientId', { clientId });
    const row = await notDeleted(query, 'c').orderBy('c.id').limit(1).getRawOne<Record<string, unknown>>();
    if (!row) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_NOT_EXISTS);
    }
    const client = toOAuth2Client(row);
    if (client.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_DISABLE);
    }
    return client;
  }
}
