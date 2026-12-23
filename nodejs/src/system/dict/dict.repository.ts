/**
 * 字典类型与字典数据表访问（DictTypeMapper、DictDataMapper）。两张表是 @TenantIgnore 的表（没有 tenant_id），
 * 不按租户过滤，也不受部门数据权限约束。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  onlyRow,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectCount, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** DictTypeDO。 */
export interface DictType {
  id: bigint;
  name: string;
  type: string;
  status: number;
  remark: string | null;
  createTime: Date;
}

const TYPE_COLUMNS = ['id', 'name', 'type', 'status', 'remark', 'create_time'];

function toDictType(row: Row, clock: ZoneClock): DictType {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    type: String(row.type),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** DictDataDO。 */
export interface DictData {
  id: bigint;
  sort: number;
  label: string;
  value: string;
  dictType: string;
  status: number;
  colorType: string | null;
  cssClass: string | null;
  remark: string | null;
  createTime: Date;
}

const DATA_COLUMNS = ['id', 'sort', 'label', 'value', 'dict_type', 'status', 'color_type', 'css_class', 'remark', 'create_time'];

function toDictData(row: Row, clock: ZoneClock): DictData {
  return {
    id: toBigInt(row.id),
    sort: toInt(row.sort),
    label: String(row.label),
    value: String(row.value),
    dictType: String(row.dict_type),
    status: toInt(row.status),
    colorType: toStringOrNull(row.color_type),
    cssClass: toStringOrNull(row.css_class),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** DictTypePageReqVO。 */
export interface DictTypePageQuery {
  page: PageParam;
  name: string | null;
  type: string | null;
  status: number | null;
  createTime: TimeRange;
}

/** DictDataPageReqVO。 */
export interface DictDataPageQuery {
  page: PageParam;
  label: string | null;
  dictType: string | null;
  status: number | null;
}

@Injectable()
export class DictRepository {
  private types(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.DICT_TYPE, 't'), 't');
  }

  private data(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(Tables.DICT_DATA, 'dd'), 'dd');
  }

  private async typeList(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<DictType[]> {
    const rows = await query.select(selectColumns('t', TYPE_COLUMNS)).orderBy('t.id').getRawMany<Row>();
    return rows.map((row) => toDictType(row, clock));
  }

  private async dataList(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<DictData[]> {
    const rows = await query.select(selectColumns('dd', DATA_COLUMNS)).orderBy('dd.id').getRawMany<Row>();
    return rows.map((row) => toDictData(row, clock));
  }

  // ---------- 字典类型 ----------

  /** DictTypeMapper#selectById / selectByName / selectByType（selectOne）：多于一行时按系统异常。 */
  async selectOneType(manager: EntityManager, clock: ZoneClock, column: 'id' | 'name' | 'type', value: unknown): Promise<DictType | null> {
    const query = this.types(manager).andWhere(`t.${column} = :value`, { value: sqlValue(value) }).limit(2);
    return onlyRow(await this.typeList(query, clock), `字典类型的 ${column}`);
  }

  selectTypesByIds(manager: EntityManager, clock: ZoneClock, ids: readonly bigint[]): Promise<DictType[]> {
    return this.typeList(this.types(manager).andWhere('t.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  selectAllTypes(manager: EntityManager, clock: ZoneClock): Promise<DictType[]> {
    return this.typeList(this.types(manager), clock);
  }

  /** DictTypeMapper#selectPage：name、type 模糊，status 相等，create_time 区间，按 id 倒序。 */
  selectTypePage(manager: EntityManager, clock: ZoneClock, req: DictTypePageQuery): Promise<PageResult<DictType>> {
    return selectPage(
      () => {
        const query = likeIfPresent(likeIfPresent(this.types(manager), 't.name', req.name), 't.type', req.type);
        return betweenIfPresent(eqIfPresent(query, 't.status', req.status), 't.create_time', req.createTime);
      },
      selectColumns('t', TYPE_COLUMNS),
      [['t.id', 'DESC']],
      req.page,
      (row) => toDictType(row, clock),
    );
  }

  insertType(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.DICT_TYPE, values);
  }

  updateTypeById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.DICT_TYPE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** DictTypeMapper#updateToDelete 的原生 SQL：不带逻辑删除条件，也不填 updater。 */
  async updateTypeToDelete(manager: EntityManager, id: bigint, deletedTime: string): Promise<void> {
    // 只改这两列、不经审计填充；用查询构造器生成方言对应的占位符（MySQL `?`、PostgreSQL `$n`）
    await manager
      .createQueryBuilder()
      .update(Tables.DICT_TYPE)
      .set({ deleted: 1, deleted_time: deletedTime })
      .where('id = :id', { id: id.toString() })
      .execute();
  }

  // ---------- 字典数据 ----------

  countDataByType(manager: EntityManager, dictType: string): Promise<bigint> {
    return selectCount(this.data(manager).andWhere('dd.dict_type = :dictType', { dictType }));
  }

  /** 按主键取出；status、dictType 为 null 时不加条件。 */
  selectDataList(manager: EntityManager, clock: ZoneClock, status: number | null, dictType: string | null): Promise<DictData[]> {
    return this.dataList(eqIfPresent(eqIfPresent(this.data(manager), 'dd.status', status), 'dd.dict_type', dictType), clock);
  }

  /** DictDataMapper#selectById / selectByDictTypeAndValue（selectOne）：多于一行时按系统异常。 */
  async selectOneData(manager: EntityManager, clock: ZoneClock, conditions: Readonly<Record<string, unknown>>): Promise<DictData | null> {
    let query = this.data(manager);
    for (const [column, value] of Object.entries(conditions)) {
      query = query.andWhere(`dd.${column} = :${column}`, { [column]: sqlValue(value) });
    }
    return onlyRow(await this.dataList(query.limit(2), clock), '字典数据');
  }

  /** DictDataMapper#selectPage：label 模糊，dict_type、status 相等，按 dict_type、sort 倒序。 */
  selectDataPage(manager: EntityManager, clock: ZoneClock, req: DictDataPageQuery): Promise<PageResult<DictData>> {
    return selectPage(
      () => eqIfPresent(eqIfPresent(likeIfPresent(this.data(manager), 'dd.label', req.label), 'dd.dict_type', req.dictType), 'dd.status', req.status),
      selectColumns('dd', DATA_COLUMNS),
      [
        ['dd.dict_type', 'DESC'],
        ['dd.sort', 'DESC'],
      ],
      req.page,
      (row) => toDictData(row, clock),
    );
  }

  insertData(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.DICT_DATA, values);
  }

  updateDataById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(Tables.DICT_DATA)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteDataByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(Tables.DICT_DATA).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}
