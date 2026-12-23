/**
 * 文件配置、文件记录与 DB 存储器内容的表访问（FileConfigMapper、FileMapper、FileContentMapper）。三张表的 DO 标注
 * @TenantIgnore，没有 tenant_id 列，所有租户共用。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  bitToBoolean,
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, param, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';

export const FILE_CONFIG_TABLE = 'infra_file_config';
export const FILE_TABLE = 'infra_file';
export const FILE_CONTENT_TABLE = 'infra_file_content';

export const FILE_CONFIG_COLUMNS = ['id', 'name', 'storage', 'remark', 'master', 'config', 'create_time'];
export const FILE_COLUMNS = ['id', 'config_id', 'name', 'path', 'url', 'type', 'size', 'create_time'];
export const FILE_CONTENT_COLUMNS = ['id', 'config_id', 'path', 'content'];

type Row = Record<string, unknown>;
type Select = SelectQueryBuilder<ObjectLiteral>;

/** FileConfigDO（config 为库里的 JSON 原文）。 */
export interface FileConfigRow {
  id: bigint;
  name: string;
  storage: number;
  remark: string | null;
  master: boolean;
  config: string;
  createTime: Date;
}

/** FileDO。 */
export interface FileRow {
  id: bigint;
  configId: bigint | null;
  name: string | null;
  path: string;
  url: string;
  type: string | null;
  size: bigint | null;
  createTime: Date;
}

export interface FileConfigPageQuery {
  page: PageParam;
  name: string | null;
  storage: number | null;
  createTime: TimeRange;
}

export interface FilePageQuery {
  page: PageParam;
  path: string | null;
  type: string | null;
  createTime: TimeRange;
}

function toFileConfig(row: Row, clock: ZoneClock): FileConfigRow {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    storage: toInt(row.storage),
    remark: toStringOrNull(row.remark),
    master: bitToBoolean(row.master),
    config: String(row.config),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toFile(row: Row, clock: ZoneClock): FileRow {
  return {
    id: toBigInt(row.id),
    configId: toBigIntOrNull(row.config_id),
    name: toStringOrNull(row.name),
    path: String(row.path),
    url: String(row.url),
    type: toStringOrNull(row.type),
    size: toBigIntOrNull(row.size),
    createTime: clock.parse(String(row.create_time)),
  };
}

function columnsOf(alias: string, columns: readonly string[]): string[] {
  return columns.map((column) => `${alias}.${column} AS ${column}`);
}

function whereId(query: Select, column: string, id: bigint): Select {
  const name = param();
  return query.andWhere(`${column} = :${name}`, { [name]: sqlValue(id) });
}

@Injectable()
export class FileConfigRepository {
  private select(manager: EntityManager): Select {
    return notDeleted(manager.createQueryBuilder().from(FILE_CONFIG_TABLE, 'c'), 'c');
  }

  /** FileConfigMapper#selectById：不存在时为 null。 */
  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<FileConfigRow | null> {
    const row = await whereId(this.select(manager), 'c.id', id)
      .select(columnsOf('c', FILE_CONFIG_COLUMNS))
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toFileConfig(row, clock);
  }

  /** FileConfigMapper#selectByIds：不存在的编号没有对应的行。 */
  async selectByIds(manager: EntityManager, clock: ZoneClock, ids: readonly bigint[]): Promise<FileConfigRow[]> {
    if (ids.length === 0) {
      return [];
    }
    const rows = await this.select(manager)
      .andWhere('c.id IN (:...ids)', { ids: sqlValue(ids) })
      .select(columnsOf('c', FILE_CONFIG_COLUMNS))
      .getRawMany<Row>();
    return rows.map((row) => toFileConfig(row, clock));
  }

  /** FileConfigMapper#selectByMaster：主配置，最多取两行（调用方判断没有或多于一行）。 */
  async selectMasters(manager: EntityManager, clock: ZoneClock): Promise<FileConfigRow[]> {
    const rows = await this.select(manager)
      // master 在 MySQL 为 bit(1)、PostgreSQL 为 bool（不能与整数字面量比较），值绑定为 true
      .andWhere('c.master = :master', { master: true })
      .select(columnsOf('c', FILE_CONFIG_COLUMNS))
      .orderBy('c.id')
      .limit(2)
      .getRawMany<Row>();
    return rows.map((row) => toFileConfig(row, clock));
  }

  /** FileConfigMapper#selectPage：名称模糊、存储器精确、创建时间区间，编号倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: FileConfigPageQuery): Promise<PageResult<FileConfigRow>> {
    return selectPage(
      () => betweenIfPresent(eqIfPresent(likeIfPresent(this.select(manager), 'c.name', req.name), 'c.storage', req.storage), 'c.create_time', req.createTime),
      columnsOf('c', FILE_CONFIG_COLUMNS),
      [['c.id', 'DESC']],
      req.page,
      (row) => toFileConfig(row, clock),
    );
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, FILE_CONFIG_TABLE, values);
  }

  /** 按编号更新（ids 为 null 时更新全部未删除的行）。 */
  update(manager: EntityManager, ids: readonly bigint[] | null, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(FILE_CONFIG_TABLE));
    if (ids !== null) {
      query.andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    }
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(FILE_CONFIG_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}

@Injectable()
export class FileRepository {
  private select(manager: EntityManager): Select {
    return notDeleted(manager.createQueryBuilder().from(FILE_TABLE, 'f'), 'f');
  }

  async selectById(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<FileRow | null> {
    const row = await whereId(this.select(manager), 'f.id', id).select(columnsOf('f', FILE_COLUMNS)).limit(1).getRawOne<Row>();
    return row === undefined ? null : toFile(row, clock);
  }

  /** 按编号批量查询（编号升序）。 */
  async selectByIds(manager: EntityManager, clock: ZoneClock, ids: readonly bigint[]): Promise<FileRow[]> {
    if (ids.length === 0) {
      return [];
    }
    const rows = await this.select(manager)
      .andWhere('f.id IN (:...ids)', { ids: sqlValue(ids) })
      .select(columnsOf('f', FILE_COLUMNS))
      .orderBy('f.id')
      .getRawMany<Row>();
    return rows.map((row) => toFile(row, clock));
  }

  /** FileMapper#selectByConfigIdAndPath：同一路径有多条记录时取编号最大的一条。 */
  async selectByConfigIdAndPath(manager: EntityManager, clock: ZoneClock, configId: bigint, path: string): Promise<FileRow | null> {
    const name = param();
    const row = await whereId(this.select(manager), 'f.config_id', configId)
      .andWhere(`f.path = :${name}`, { [name]: path })
      .select(columnsOf('f', FILE_COLUMNS))
      .orderBy('f.id', 'DESC')
      .limit(1)
      .getRawOne<Row>();
    return row === undefined ? null : toFile(row, clock);
  }

  /** FileMapper#selectPage：路径、类型模糊，创建时间区间，编号倒序。 */
  selectPage(manager: EntityManager, clock: ZoneClock, req: FilePageQuery): Promise<PageResult<FileRow>> {
    return selectPage(
      () => betweenIfPresent(likeIfPresent(likeIfPresent(this.select(manager), 'f.path', req.path), 'f.type', req.type), 'f.create_time', req.createTime),
      columnsOf('f', FILE_COLUMNS),
      [['f.id', 'DESC']],
      req.page,
      (row) => toFile(row, clock),
    );
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, FILE_TABLE, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列；不存在的编号匹配不到行。 */
  deleteByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(manager.createQueryBuilder().update(FILE_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }
}

@Injectable()
export class FileContentRepository {
  /** DBFileClient#getContent：同配置同路径按编号取最后一行的内容；没有时为 null。 */
  async selectLatest(manager: EntityManager, configId: bigint, path: string): Promise<Buffer | null> {
    const name = param();
    const row = await whereId(notDeleted(manager.createQueryBuilder().from(FILE_CONTENT_TABLE, 'c'), 'c'), 'c.config_id', configId)
      .andWhere(`c.path = :${name}`, { [name]: path })
      .select('c.content', 'content')
      .orderBy('c.id', 'DESC')
      .limit(1)
      .getRawOne<Row>();
    if (row === undefined) {
      return null;
    }
    if (!Buffer.isBuffer(row.content)) {
      throw new SystemError('infra_file_content.content 读出的不是二进制');
    }
    return row.content;
  }

  insert(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, FILE_CONTENT_TABLE, values);
  }

  /** FileContentMapper#deleteByConfigIdAndPath：逻辑删除该路径的所有行（按条件删除，只改 deleted）。 */
  deleteByConfigIdAndPath(manager: EntityManager, configId: bigint, path: string): Promise<number> {
    const name = param();
    return markDeleted(
      manager
        .createQueryBuilder()
        .update(FILE_CONTENT_TABLE)
        .andWhere('config_id = :configId', { configId: sqlValue(configId) })
        .andWhere(`path = :${name}`, { [name]: path }),
    );
  }
}
