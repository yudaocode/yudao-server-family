/**
 * OAuth2 客户端（OAuth2ClientServiceImpl）：登录与刷新时的客户端校验，以及管理后台的增删改查。
 * system_oauth2_client 没有 tenant_id 列。与 Java 的差异：Java 按 oauth_client 缓存客户端，这里每次查库。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { quoteJson } from '../../framework/apilog/json.js';
import { insertAudit, insertedId, notDeleted, onlyRow, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { type OAuth2Client, Tables, toOAuth2Client } from '../entity/tables.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { type OAuth2ClientPageQuery, OAuth2ClientRepository, type OAuth2ClientRow } from './oauth2-client.repository.js';
import type { OAuth2ClientSaveReqVO } from './oauth2.dto.js';

/** 请求已通过 @NotNull 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`OAuth2 客户端的 ${field} 为 null`);
  }
  return value;
}

/** JacksonTypeHandler 写 `List<String>`：null 为 NULL，否则 JSON 数组（null 成员写 null）。 */
export function encodeList(list: ReadonlyArray<string | null> | null): string | null {
  if (list === null) {
    return null;
  }
  return `[${list.map((item) => (item === null ? 'null' : quoteJson(item))).join(',')}]`;
}

@Injectable()
export class OAuth2ClientService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(OAuth2ClientRepository) private readonly repository: OAuth2ClientRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** 客户端存在且启用；同一编号有多行时按系统异常（selectOne）。不校验密钥、授权类型、scope 与回调地址，登录与刷新都不传。 */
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
    const rows = await notDeleted(query, 'c').orderBy('c.id').limit(2).getRawMany<Record<string, unknown>>();
    const row = onlyRow(rows, 'OAuth2ClientMapper#selectByClientId');
    if (row === null) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_NOT_EXISTS);
    }
    const client = toOAuth2Client(row);
    if (client.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_DISABLE);
    }
    return client;
  }

  /** OAuth2ClientServiceImpl#createOAuth2Client：先查 client_id 是否已被占用，再按请求的字段照写（BeanUtils 同名复制，含 id）。 */
  async createOAuth2Client(operator: bigint | null, req: OAuth2ClientSaveReqVO): Promise<bigint> {
    await this.validateClientIdExists(null, present(req.clientId, 'clientId'));
    const values: Record<string, unknown> = {
      client_id: req.clientId,
      secret: req.secret,
      name: req.name,
      logo: req.logo,
      description: req.description,
      status: req.status,
      access_token_validity_seconds: req.accessTokenValiditySeconds,
      refresh_token_validity_seconds: req.refreshTokenValiditySeconds,
      redirect_uris: encodeList(req.redirectUris),
      authorized_grant_types: encodeList(req.authorizedGrantTypes),
      scopes: encodeList(req.scopes),
      auto_approve_scopes: encodeList(req.autoApproveScopes),
      authorities: encodeList(req.authorities),
      resource_ids: encodeList(req.resourceIds),
      additional_information: req.additionalInformation,
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, values));
  }

  /**
   * OAuth2ClientServiceImpl#updateOAuth2Client：id 为 null 时 selectById 查不到，报不存在；updateById 只写非 null 的字段
   * （列表为 null 时不改，空数组写 `[]`）。
   */
  async updateOAuth2Client(operator: bigint | null, req: OAuth2ClientSaveReqVO): Promise<void> {
    if (req.id === null) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_NOT_EXISTS);
    }
    await this.validateOAuth2ClientExists(req.id);
    await this.validateClientIdExists(req.id, present(req.clientId, 'clientId'));
    const values: Record<string, unknown> = {
      client_id: req.clientId,
      secret: req.secret,
      name: req.name,
      logo: req.logo,
      status: req.status,
      access_token_validity_seconds: req.accessTokenValiditySeconds,
      refresh_token_validity_seconds: req.refreshTokenValiditySeconds,
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'description', req.description);
    setIfNotNull(values, 'redirect_uris', encodeList(req.redirectUris));
    setIfNotNull(values, 'authorized_grant_types', encodeList(req.authorizedGrantTypes));
    setIfNotNull(values, 'scopes', encodeList(req.scopes));
    setIfNotNull(values, 'auto_approve_scopes', encodeList(req.autoApproveScopes));
    setIfNotNull(values, 'authorities', encodeList(req.authorities));
    setIfNotNull(values, 'resource_ids', encodeList(req.resourceIds));
    setIfNotNull(values, 'additional_information', req.additionalInformation);
    await this.repository.updateById(this.manager, req.id, values);
  }

  /** OAuth2ClientServiceImpl#deleteOAuth2Client：先校验存在，deleteById 逻辑删除同时写 updater 与 update_time。 */
  async deleteOAuth2Client(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateOAuth2ClientExists(id);
    await this.repository.deleteByIds(this.manager, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** OAuth2ClientServiceImpl#deleteOAuth2ClientList：deleteByIds，不校验存在；null 成员匹配不到行。 */
  async deleteOAuth2ClientList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** OAuth2ClientServiceImpl#getOAuth2Client。 */
  getOAuth2Client(id: bigint): Promise<OAuth2ClientRow | null> {
    return this.repository.selectById(this.manager, this.clock, id);
  }

  /** OAuth2ClientServiceImpl#getOAuth2ClientPage。 */
  getOAuth2ClientPage(req: OAuth2ClientPageQuery): Promise<PageResult<OAuth2ClientRow>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }

  private async validateOAuth2ClientExists(id: bigint): Promise<void> {
    if ((await this.getOAuth2Client(id)) === null) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_NOT_EXISTS);
    }
  }

  /**
   * OAuth2ClientServiceImpl#validateClientIdExists：查到另一条（或新建时查到任何一条）即报编号已存在。库里同一 client_id
   * 有多行时按系统异常（selectOne）。
   */
  private async validateClientIdExists(id: bigint | null, clientId: string): Promise<void> {
    const found = await this.repository.selectByClientId(this.manager, this.clock, clientId);
    if (found === null) {
      return;
    }
    if (id === null || found.id !== id) {
      throw exception(ErrorCodes.OAUTH2_CLIENT_EXISTS);
    }
  }
}
