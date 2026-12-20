/**
 * 租户、租户套餐管理的表访问（TenantMapper、TenantPackageMapper 的管理部分）。两张表都是 @TenantIgnore，没有 tenant_id。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  parseNullableLongSet,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { findInSet } from '../../framework/db/dialect.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { hashSetOrder } from '../../framework/common/util/collection/hash-set-order.js';
import { isBlankChar } from '../../framework/common/util/string/string.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** TenantDO。 */
export interface TenantRow {
  id: bigint;
  name: string;
  contactUserId: bigint | null;
  contactName: string;
  contactMobile: string | null;
  status: number;
  /** StringListTypeHandler：库里为 NULL 时为 null，否则按逗号拆分、去空白、丢弃空项（StrUtil.splitTrim）。 */
  websites: string[] | null;
  packageId: bigint;
  expireTime: Date;
  accountCount: number;
  createTime: Date;
}

const TENANT_COLUMNS = [
  'id',
  'name',
  'contact_user_id',
  'contact_name',
  'contact_mobile',
  'status',
  'websites',
  'package_id',
  'expire_time',
  'account_count',
  'create_time',
];

/** StrUtil.trim：去掉首尾 CharUtil#isBlankChar 的字符。 */
function hutoolTrim(value: string): string {
  const chars = Array.from(value);
  let start = 0;
  let end = chars.length;
  while (start < end && isBlankChar(chars[start]!.codePointAt(0)!)) {
    start++;
  }
  while (end > start && isBlankChar(chars[end - 1]!.codePointAt(0)!)) {
    end--;
  }
  return chars.slice(start, end).join('');
}

/** StrUtil.splitTrim(value, ",")：拆分后去首尾空白，丢弃空项。 */
export function splitWebsites(value: unknown): string[] | null {
  if (value === null || value === undefined) {
    return null;
  }
  return String(value)
    .split(',')
    .map(hutoolTrim)
    .filter((item) => item !== '');
}

/** CollUtil.join(list, ",")：null 成员写成文本 `null`。 */
export function joinWebsites(websites: ReadonlyArray<string | null>): string {
  return websites.map((item) => (item === null ? 'null' : item)).join(',');
}

function toTenantRow(row: Row, clock: ZoneClock): TenantRow {
  const contactUserId = row.contact_user_id;
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    contactUserId: contactUserId === null || contactUserId === undefined ? null : toBigInt(contactUserId),
    contactName: String(row.contact_name),
    contactMobile: toStringOrNull(row.contact_mobile),
    status: toInt(row.status),
    websites: splitWebsites(row.websites),
    packageId: toBigInt(row.package_id),
    expireTime: clock.parse(String(row.expire_time)),
    accountCount: toInt(row.account_count),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** TenantPackageDO。 */
export interface TenantPackageRow {
  id: bigint;
  name: string;
  status: number;
  remark: string | null;
  /**
   * 按 Java HashSet 的遍历顺序；库里为 NULL 或空白时为 null。Java 写入的历史行可能含 null 成员（TenantPackageSaveReqVO
   * 的 `Set<Long>` 允许 null，JacksonTypeHandler 写成 `[null]`）：读取与展示原样保留，授权与菜单范围只用有效编号。
   */
  menuIds: Array<bigint | null> | null;
  createTime: Date;
}

const PACKAGE_COLUMNS = ['id', 'name', 'status', 'remark', 'menu_ids', 'create_time'];

function toPackageRow(row: Row, clock: ZoneClock): TenantPackageRow {
  const menuIds = parseNullableLongSet(row.menu_ids);
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    menuIds: menuIds === null ? null : hashSetOrder(menuIds),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** TenantPageReqVO。 */
export interface TenantPageQuery {
  page: PageParam;
  name: string | null;
  contactName: string | null;
  contactMobile: string | null;
  status: number | null;
  createTime: TimeRange;
}

/** TenantPackagePageReqVO。 */
export interface TenantPackagePageQuery {
  page: PageParam;
  name: string | null;
  status: number | null;
  remark: string | null;
  createTime: TimeRange;
}

/** MyBatis-Plus selectOne：没有行为 null，多于一行时 TooManyResultsException（按系统异常）。rows 至少取 2 行。 */
function selectOne<T>(rows: readonly T[], label: string, value: string): T | null {
  if (rows.length > 1) {
    throw new SystemError(`有多个未删除的${label} ${JSON.stringify(value)}（selectOne 返回多行）`);
  }
  return rows[0] ?? null;
}

export type RowLock = 'none' | 'share' | 'update';

function withLock(query: SelectQueryBuilder<ObjectLiteral>, lock: RowLock): SelectQueryBuilder<ObjectLiteral> {
  if (lock === 'share') {
    return query.setLock('pessimistic_read');
  }
  if (lock === 'update') {
    return query.setLock('pessimistic_write');
  }
  return query;
}

@Injectable()
export class TenantAdminRepository {
  private tenants(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.TENANT, 't'), 't');
  }

  private packages(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.TENANT_PACKAGE, 'p'), 'p');
  }

  private async tenantList(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<TenantRow[]> {
    const rows = await query.select(selectColumns('t', TENANT_COLUMNS)).addOrderBy('t.id').getRawMany<Row>();
    return rows.map((row) => toTenantRow(row, clock));
  }

  private async packageList(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<TenantPackageRow[]> {
    const rows = await query.select(selectColumns('p', PACKAGE_COLUMNS)).addOrderBy('p.id').getRawMany<Row>();
    return rows.map((row) => toPackageRow(row, clock));
  }

  // ---------- 租户 ----------

  async selectTenantById(manager: EntityManager, clock: ZoneClock, id: bigint, lock: RowLock = 'none'): Promise<TenantRow | null> {
    const query = withLock(this.tenants(manager).andWhere('t.id = :id', { id: sqlValue(id) }).limit(1), lock);
    return (await this.tenantList(query, clock))[0] ?? null;
  }

  /** TenantMapper#selectByName（selectOne：多于一行未删除的同名租户时按系统异常，同 Java TooManyResultsException）。 */
  async selectTenantByName(manager: EntityManager, clock: ZoneClock, name: string): Promise<TenantRow | null> {
    return selectOne(await this.tenantList(this.tenants(manager).andWhere('t.name = :name', { name }).limit(2), clock), '租户名', name);
  }

  /** TenantMapper#selectListByWebsite：MyBatisUtils.findInSet；website 为 null 时条件为 NULL，匹配不到。 */
  selectTenantsByWebsite(manager: EntityManager, clock: ZoneClock, website: string | null): Promise<TenantRow[]> {
    return this.tenantList(this.tenants(manager).andWhere(findInSet(manager, 'website', 't.websites'), { website }), clock);
  }

  selectTenantsByPackageId(manager: EntityManager, clock: ZoneClock, packageId: bigint): Promise<TenantRow[]> {
    return this.tenantList(this.tenants(manager).andWhere('t.package_id = :packageId', { packageId: sqlValue(packageId) }), clock);
  }

  /** TenantMapper#selectCountByPackageId；packageId 为 null 时 `package_id = NULL` 计数为 0。 */
  async countTenantsByPackageId(manager: EntityManager, packageId: bigint | null): Promise<number> {
    const row = await this.tenants(manager)
      .select('COUNT(*)', 'total')
      .andWhere('t.package_id = :packageId', { packageId: packageId === null ? null : sqlValue(packageId) })
      .getRawOne<Row>();
    return toInt(row?.total ?? 0);
  }

  /** TenantMapper#selectPage：name、contact_name、contact_mobile 模糊，status 相等，create_time 区间，按 id 倒序。 */
  selectTenantPage(manager: EntityManager, clock: ZoneClock, req: TenantPageQuery): Promise<PageResult<TenantRow>> {
    return selectPage(
      () => {
        let query = likeIfPresent(this.tenants(manager), 't.name', req.name);
        query = likeIfPresent(query, 't.contact_name', req.contactName);
        query = likeIfPresent(query, 't.contact_mobile', req.contactMobile);
        return betweenIfPresent(eqIfPresent(query, 't.status', req.status), 't.create_time', req.createTime);
      },
      selectColumns('t', TENANT_COLUMNS),
      [['t.id', 'DESC']],
      req.page,
      (row) => toTenantRow(row, clock),
    );
  }

  insertTenant(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.TENANT, values);
  }

  updateTenantById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.TENANT)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteTenantsByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(Tables.TENANT).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }

  // ---------- 租户套餐 ----------

  async selectPackageById(manager: EntityManager, clock: ZoneClock, id: bigint, lock: RowLock = 'none'): Promise<TenantPackageRow | null> {
    const query = withLock(this.packages(manager).andWhere('p.id = :id', { id: sqlValue(id) }).limit(1), lock);
    return (await this.packageList(query, clock))[0] ?? null;
  }

  /** TenantPackageMapper#selectByName（selectOne：多于一行未删除的同名套餐时按系统异常）。 */
  async selectPackageByName(manager: EntityManager, clock: ZoneClock, name: string): Promise<TenantPackageRow | null> {
    return selectOne(await this.packageList(this.packages(manager).andWhere('p.name = :name', { name }).limit(2), clock), '套餐名', name);
  }

  selectPackagesByStatus(manager: EntityManager, clock: ZoneClock, status: number): Promise<TenantPackageRow[]> {
    return this.packageList(this.packages(manager).andWhere('p.status = :status', { status }), clock);
  }

  /** TenantPackageMapper#selectPage：name、remark 模糊，status 相等，create_time 区间，按 id 倒序。 */
  selectPackagePage(manager: EntityManager, clock: ZoneClock, req: TenantPackagePageQuery): Promise<PageResult<TenantPackageRow>> {
    return selectPage(
      () => {
        let query = likeIfPresent(this.packages(manager), 'p.name', req.name);
        query = eqIfPresent(query, 'p.status', req.status);
        query = likeIfPresent(query, 'p.remark', req.remark);
        return betweenIfPresent(query, 'p.create_time', req.createTime);
      },
      selectColumns('p', PACKAGE_COLUMNS),
      [['p.id', 'DESC']],
      req.page,
      (row) => toPackageRow(row, clock),
    );
  }

  insertPackage(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.TENANT_PACKAGE, values);
  }

  updatePackageById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.TENANT_PACKAGE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deletePackagesByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = manager.createQueryBuilder().update(Tables.TENANT_PACKAGE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }
}
