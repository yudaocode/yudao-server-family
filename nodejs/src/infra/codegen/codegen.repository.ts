/**
 * 代码生成的表定义与字段定义（CodegenTableMapper、CodegenColumnMapper）。CodegenTableDO、CodegenColumnDO 标注
 * @TenantIgnore，两张表没有 tenant_id，所有租户共用。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  bitToBoolean,
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  nullableOf,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { CodegenTemplateType } from '../enums/codegen-template-type.js';

export const CODEGEN_TABLE_TABLE = 'infra_codegen_table';
export const CODEGEN_COLUMN_TABLE = 'infra_codegen_column';

type Row = Record<string, unknown>;

/** CodegenTableDO。作者 author 列 NOT NULL 且没有默认值：登录用户没有昵称时插入由数据库报错（同 Java）。 */
export interface CodegenTable {
  id: bigint;
  dataSourceConfigId: bigint;
  scene: number;
  tableName: string;
  tableComment: string;
  remark: string | null;
  moduleName: string;
  businessName: string;
  className: string;
  classComment: string;
  author: string | null;
  templateType: number;
  frontType: number;
  parentMenuId: bigint | null;
  masterTableId: bigint | null;
  subJoinColumnId: bigint | null;
  subJoinMany: boolean | null;
  treeParentColumnId: bigint | null;
  treeNameColumnId: bigint | null;
  createTime: Date;
  updateTime: Date;
}

/** CodegenColumnDO。dictType 插入时不写，取列默认值 ''。 */
export interface CodegenColumn {
  id: bigint;
  tableId: bigint;
  columnName: string;
  dataType: string;
  columnComment: string;
  nullable: boolean;
  primaryKey: boolean;
  ordinalPosition: number;
  javaType: string;
  javaField: string;
  dictType: string | null;
  example: string | null;
  createOperation: boolean;
  updateOperation: boolean;
  listOperation: boolean;
  listOperationCondition: string;
  listOperationResult: boolean;
  htmlType: string;
  createTime: Date;
}

export const CODEGEN_TABLE_COLUMNS = [
  'id',
  'data_source_config_id',
  'scene',
  'table_name',
  'table_comment',
  'remark',
  'module_name',
  'business_name',
  'class_name',
  'class_comment',
  'author',
  'template_type',
  'front_type',
  'parent_menu_id',
  'master_table_id',
  'sub_join_column_id',
  'sub_join_many',
  'tree_parent_column_id',
  'tree_name_column_id',
  'create_time',
  'update_time',
];

export const CODEGEN_COLUMN_COLUMNS = [
  'id',
  'table_id',
  'column_name',
  'data_type',
  'column_comment',
  'nullable',
  'primary_key',
  'ordinal_position',
  'java_type',
  'java_field',
  'dict_type',
  'example',
  'create_operation',
  'update_operation',
  'list_operation',
  'list_operation_condition',
  'list_operation_result',
  'html_type',
  'create_time',
];

function select(alias: string, columns: readonly string[]): string[] {
  return columns.map((column) => `${alias}.${column} AS ${column}`);
}

function toTable(row: Row, clock: ZoneClock): CodegenTable {
  return {
    id: toBigInt(row.id),
    dataSourceConfigId: toBigInt(row.data_source_config_id),
    scene: toInt(row.scene),
    tableName: String(row.table_name),
    tableComment: String(row.table_comment),
    remark: toStringOrNull(row.remark),
    moduleName: String(row.module_name),
    businessName: String(row.business_name),
    className: String(row.class_name),
    classComment: String(row.class_comment),
    author: toStringOrNull(row.author),
    templateType: toInt(row.template_type),
    frontType: toInt(row.front_type),
    parentMenuId: toBigIntOrNull(row.parent_menu_id),
    masterTableId: toBigIntOrNull(row.master_table_id),
    subJoinColumnId: toBigIntOrNull(row.sub_join_column_id),
    subJoinMany: nullableOf(row.sub_join_many, bitToBoolean),
    treeParentColumnId: toBigIntOrNull(row.tree_parent_column_id),
    treeNameColumnId: toBigIntOrNull(row.tree_name_column_id),
    createTime: clock.parse(String(row.create_time)),
    updateTime: clock.parse(String(row.update_time)),
  };
}

function toColumn(row: Row, clock: ZoneClock): CodegenColumn {
  return {
    id: toBigInt(row.id),
    tableId: toBigInt(row.table_id),
    columnName: String(row.column_name),
    dataType: String(row.data_type),
    columnComment: String(row.column_comment),
    nullable: bitToBoolean(row.nullable),
    primaryKey: bitToBoolean(row.primary_key),
    ordinalPosition: toInt(row.ordinal_position),
    javaType: String(row.java_type),
    javaField: String(row.java_field),
    dictType: toStringOrNull(row.dict_type),
    example: toStringOrNull(row.example),
    createOperation: bitToBoolean(row.create_operation),
    updateOperation: bitToBoolean(row.update_operation),
    listOperation: bitToBoolean(row.list_operation),
    listOperationCondition: String(row.list_operation_condition),
    listOperationResult: bitToBoolean(row.list_operation_result),
    htmlType: String(row.html_type),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** CodegenTablePageReqVO。 */
export interface CodegenTablePageQuery {
  page: PageParam;
  tableName: string | null;
  tableComment: string | null;
  className: string | null;
  createTime: TimeRange;
}

@Injectable()
export class CodegenRepository {
  private tables(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(CODEGEN_TABLE_TABLE, 't'), 't');
  }

  private columns(manager: EntityManager): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(manager.createQueryBuilder().from(CODEGEN_COLUMN_TABLE, 'c'), 'c');
  }

  private async tableList(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<CodegenTable[]> {
    const rows = await query.select(select('t', CODEGEN_TABLE_COLUMNS)).getRawMany<Row>();
    return rows.map((row) => toTable(row, clock));
  }

  /** CodegenTableMapper#selectById：不存在（含 id 为 null）时为 null。 */
  async selectTableById(manager: EntityManager, clock: ZoneClock, id: bigint | null): Promise<CodegenTable | null> {
    if (id === null) {
      return null;
    }
    const rows = await this.tableList(this.tables(manager).andWhere('t.id = :id', { id: sqlValue(id) }).limit(1), clock);
    return rows[0] ?? null;
  }

  /** CodegenTableMapper#selectByTableNameAndDataSourceConfigId（selectOne）：取最多 limit 行，由调用方判断多于一行。 */
  selectTablesByName(manager: EntityManager, clock: ZoneClock, tableName: string, dataSourceConfigId: bigint, limit: number): Promise<CodegenTable[]> {
    const query = this.tables(manager)
      .andWhere('t.table_name = :tableName', { tableName })
      .andWhere('t.data_source_config_id = :dataSourceConfigId', { dataSourceConfigId: sqlValue(dataSourceConfigId) })
      .limit(limit);
    return this.tableList(query, clock);
  }

  /** CodegenTableMapper#selectListByDataSourceConfigId（没有排序条件）。 */
  selectTableList(manager: EntityManager, clock: ZoneClock, dataSourceConfigId: bigint): Promise<CodegenTable[]> {
    const query = this.tables(manager).andWhere('t.data_source_config_id = :dataSourceConfigId', {
      dataSourceConfigId: sqlValue(dataSourceConfigId),
    });
    return this.tableList(query, clock);
  }

  /** CodegenTableMapper#selectListByTemplateTypeAndMasterTableId：主表的子表，按编号升序。 */
  selectSubTables(manager: EntityManager, clock: ZoneClock, masterTableId: bigint): Promise<CodegenTable[]> {
    const query = this.tables(manager)
      .andWhere('t.template_type = :templateType', { templateType: CodegenTemplateType.SUB })
      .andWhere('t.master_table_id = :masterTableId', { masterTableId: sqlValue(masterTableId) })
      .orderBy('t.id', 'ASC');
    return this.tableList(query, clock);
  }

  /** CodegenTableMapper#selectPage：表名、表描述、类名模糊匹配，创建时间区间，按更新时间倒序。 */
  selectTablePage(manager: EntityManager, clock: ZoneClock, req: CodegenTablePageQuery): Promise<PageResult<CodegenTable>> {
    return selectPage(
      () => {
        let query = likeIfPresent(this.tables(manager), 't.table_name', req.tableName);
        query = likeIfPresent(query, 't.table_comment', req.tableComment);
        query = likeIfPresent(query, 't.class_name', req.className);
        return betweenIfPresent(query, 't.create_time', req.createTime);
      },
      select('t', CODEGEN_TABLE_COLUMNS),
      [['t.update_time', 'DESC']],
      req.page,
      (row) => toTable(row, clock),
    );
  }

  insertTable(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, CODEGEN_TABLE_TABLE, values);
  }

  updateTableById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(CODEGEN_TABLE_TABLE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteTableByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return markDeleted(manager.createQueryBuilder().update(CODEGEN_TABLE_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }

  /** CodegenColumnMapper#selectListByTableId：按 ordinal_position 升序。 */
  async selectColumns(manager: EntityManager, clock: ZoneClock, tableId: bigint): Promise<CodegenColumn[]> {
    const rows = await this.columns(manager)
      .select(select('c', CODEGEN_COLUMN_COLUMNS))
      .andWhere('c.table_id = :tableId', { tableId: sqlValue(tableId) })
      .orderBy('c.ordinal_position', 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toColumn(row, clock));
  }

  insertColumn(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, CODEGEN_COLUMN_TABLE, values);
  }

  updateColumnById(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(manager.createQueryBuilder().update(CODEGEN_COLUMN_TABLE)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** CodegenColumnMapper#deleteByIds：逻辑删除并填充审计列。 */
  deleteColumnsByIds(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return markDeleted(manager.createQueryBuilder().update(CODEGEN_COLUMN_TABLE).andWhere('id IN (:...ids)', { ids: sqlValue(ids) }), audit);
  }

  /** CodegenColumnMapper#deleteListByTableId(s)：按 table_id 条件删除（MyBatis-Plus delete(wrapper) 的逻辑删除只改 deleted）。 */
  deleteColumnsByTableIds(manager: EntityManager, tableIds: readonly bigint[]): Promise<number> {
    return markDeleted(
      manager.createQueryBuilder().update(CODEGEN_COLUMN_TABLE).andWhere('table_id IN (:...tableIds)', { tableIds: sqlValue(tableIds) }),
    );
  }
}
