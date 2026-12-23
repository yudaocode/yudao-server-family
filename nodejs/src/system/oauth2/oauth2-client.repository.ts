/**
 * OAuth2 客户端表访问（OAuth2ClientMapper）。system_oauth2_client 没有 tenant_id 列，所有租户共用。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import { executeUpdate, insertRow, markDeleted, notDeleted, onlyRow, sqlValue, toBigInt, toInt, toStringOrNull } from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** OAuth2ClientDO。列表列是库里的 JSON 文本（JacksonTypeHandler）。 */
export interface OAuth2ClientRow {
  id: bigint;
  clientId: string;
  secret: string;
  name: string;
  logo: string;
  description: string | null;
  status: number;
  accessTokenValiditySeconds: number;
  refreshTokenValiditySeconds: number;
  redirectUris: string | null;
  authorizedGrantTypes: string | null;
  scopes: string | null;
  autoApproveScopes: string | null;
  authorities: string | null;
  resourceIds: string | null;
  additionalInformation: string | null;
  createTime: Date;
}

export const OAUTH2_CLIENT_COLUMNS = [
  'id',
  'client_id',
  'secret',
  'name',
  'logo',
  'description',
  'status',
  'access_token_validity_seconds',
  'refresh_token_validity_seconds',
  'redirect_uris',
  'authorized_grant_types',
  'scopes',
  'auto_approve_scopes',
  'authorities',
  'resource_ids',
  'additional_information',
  'create_time',
];

function toClient(row: Row, clock: ZoneClock): OAuth2ClientRow {
  return {
    id: toBigInt(row.id),
    clientId: String(row.client_id),
    secret: String(row.secret),
    name: String(row.name),
    logo: String(row.logo),
    description: toStringOrNull(row.description),
    status: toInt(row.status),
    accessTokenValiditySeconds: toInt(row.access_token_validity_seconds),
    refreshTokenValiditySeconds: toInt(row.refresh_token_validity_seconds),
    redirectUris: toStringOrNull(row.redirect_uris),
    authorizedGrantTypes: toStringOrNull(row.authorized_grant_types),
    scopes: toStringOrNull(row.scopes),
    autoApproveScopes: toStringOrNull(row.auto_approve_scopes),
    authorities: toStringOrNull(row.authorities),
    resourceIds: toStringOrNull(row.resource_ids),
    additionalInformation: toStringOrNull(row.additional_information),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** OAuth2ClientPageReqVO。 */
export interface OAuth2ClientPageQuery {
  page: PageParam;
  name: string | null;
  status: number | null;
}

@Injectable()
export class OAuth2ClientRepository {
  private select(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.OAUTH2_CLIENT, 'c'), 'c');
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<OAuth2ClientRow | null> {
    const row = await this.select(manager)
      .select(selectColumns('c', OAUTH2_CLIENT_COLUMNS))
      .andWhere('c.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toClient(row, clock);
  }

  /** OAuth2ClientMapper#selectByClientId（selectOne）：多于一行时按系统异常。 */
  async selectByClientId(manager: EntityManager, clock: ZoneClock, clientId: string): Promise<OAuth2ClientRow | null> {
    const rows = await this.select(manager)
      .select(selectColumns('c', OAUTH2_CLIENT_COLUMNS))
      .andWhere('c.client_id = :clientId', { clientId })
      .orderBy('c.id', 'ASC')
      .limit(2)
      .getRawMany<Row>();
    const row = onlyRow(rows, 'OAuth2ClientMapper#selectByClientId');
    return row === null ? null : toClient(row, clock);
  }

  /** OAuth2ClientMapper#selectPage：name 模糊、status 相等，按 id 倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: OAuth2ClientPageQuery): Promise<PageResult<OAuth2ClientRow>> {
    return selectPage(
      () => eqIfPresent(likeIfPresent(this.select(manager), 'c.name', req.name), 'c.status', req.status),
      selectColumns('c', OAUTH2_CLIENT_COLUMNS),
      [['c.id', 'DESC']],
      req.page,
      (row) => toClient(row, clock),
    );
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.OAUTH2_CLIENT, values);
  }

  updateById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.OAUTH2_CLIENT)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(Tables.OAUTH2_CLIENT).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
