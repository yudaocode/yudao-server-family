/**
 * 代码生成（CodegenServiceImpl、DatabaseTableServiceImpl）。数据库表结构经数据源配置读取：编号 0 是本服务的主库（用本服务
 * 的数据源），其它数据源每次新建连接、用完关闭。生成的代码见 engine.ts。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, GlobalErrorCodes, SystemError } from '../../framework/common/exception/service-exception.js';
import type { LongList } from '../../framework/web/binding/request-params.js';
import { DataSourceConfigService } from '../datasource/data-source-config.service.js';
import { ErrorCodes } from '../enums/error-code.js';
import { buildColumns, buildTable, type BuiltColumn, isMasterTemplate } from './builder.js';
import { CodegenFrontType } from '../enums/codegen-front-type.js';
import { CodegenScene } from '../enums/codegen-scene.js';
import { CodegenTemplateType } from '../enums/codegen-template-type.js';
import type { CodegenCreateListReqVO, CodegenUpdateReqVO } from './codegen.dto.js';
import { type CodegenColumn, CodegenRepository, type CodegenTable, type CodegenTablePageQuery } from './codegen.repository.js';
import { execute, type GenFile, simpleClassNameOf, UnsupportedTemplateError } from './engine/engine.js';
import { dbTypeOfUrl, type DbTable, type DbTableInfo, type MetaDialect, MetaReader } from './meta/meta.js';
import { lowerFirst, removePrefix, upperFirst } from './meta/naming.js';
import { DbType } from '../../framework/db/enums/db-type.js';

/** 编号 0 的主库读表结构的方言，没有列出的是 MySQL、MariaDB。 */
const MASTER_DIALECTS: Readonly<Record<string, MetaDialect>> = { [DbType.POSTGRE_SQL]: 'postgresql', [DbType.SQL_SERVER]: 'sqlserver' };

/** bit(1) 列的写入值。 */
function bit(value: boolean): number {
  return value ? 1 : 0;
}

/** CodegenServiceImpl#validateTableInfo：表不存在、表注释为空、没有字段、第一个注释为空的字段。 */
function validateTableInfo(info: DbTableInfo | null): DbTableInfo {
  if (info === null) {
    throw exception(ErrorCodes.CODEGEN_IMPORT_TABLE_NULL);
  }
  if (info.comment === '') {
    throw exception(ErrorCodes.CODEGEN_TABLE_INFO_TABLE_COMMENT_IS_NULL);
  }
  if (info.fields.length === 0) {
    throw exception(ErrorCodes.CODEGEN_IMPORT_COLUMNS_NULL);
  }
  const missing = info.fields.find((field) => field.comment === '');
  if (missing !== undefined) {
    throw exception(ErrorCodes.CODEGEN_TABLE_INFO_COLUMN_COMMENT_IS_NULL, missing.name);
  }
  return info;
}

/** 错误文案里 Long 参数为 null 时 Java 输出 null。 */
function javaNullable(id: bigint | null): string {
  return id === null ? 'null' : id.toString();
}

/**
 * CodegenEngine#initBindingMap 对主子表的命名检查：子表规范化类名与主表、其它子表重复（013）；MASTER_NORMAL、
 * MASTER_INNER 时子表属性名与主表字段重复（014）。
 */
function validateMasterSymbols(table: CodegenTable, columns: readonly CodegenColumn[], subTables: readonly CodegenTable[]): void {
  const symbols = new Set([simpleClassNameOf(table.className, table.moduleName)]);
  const merge = table.templateType === CodegenTemplateType.MASTER_NORMAL || table.templateType === CodegenTemplateType.MASTER_INNER;
  const fields = new Set(merge ? columns.map((column) => column.javaField) : []);
  for (const sub of subTables) {
    const name = removePrefix(sub.className, upperFirst(sub.moduleName));
    if (symbols.has(name)) {
      throw exception(ErrorCodes.CODEGEN_MASTER_TABLE_NAME_DUPLICATE, name);
    }
    symbols.add(name);
    const field = lowerFirst(name) + (sub.subJoinMany === true ? 's' : '');
    if (merge) {
      if (fields.has(field)) {
        throw exception(ErrorCodes.CODEGEN_MASTER_TABLE_FIELD_DUPLICATE, field);
      }
      fields.add(field);
    }
  }
}

/** 一张待导入表的读取结果：Java 在事务里逐张读取、校验、插入，读取失败（系统异常）发生在该表的位置。 */
interface TableRead {
  info: DbTableInfo | null;
  error: unknown;
}

@Injectable()
export class CodegenService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(CodegenRepository) private readonly repository: CodegenRepository,
    @Inject(DataSourceConfigService) private readonly dataSources: DataSourceConfigService,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  /**
   * 打开数据源读取表结构。数据源不存在、连不上都按系统异常（Java 分别是 Assert.notNull 的 IllegalArgumentException 与
   * Generator 建连失败）。
   */
  private async withReader<T>(dataSourceConfigId: bigint, read: (reader: MetaReader) => Promise<T>): Promise<T> {
    const connection = await this.dataSources.openDataSource(dataSourceConfigId);
    if (connection === null) {
      // 编号 0 的主库：方言随本服务的连接；其它数据源的方言由 JDBC 地址决定（jdbc.ts openJdbc）
      const dialect = MASTER_DIALECTS[this.dataSource.options.type] ?? 'mysql';
      return read(new MetaReader((sql, params) => this.dataSource.query<Array<Record<string, unknown>>>(sql, [...params]), dialect));
    }
    try {
      return await read(new MetaReader((sql, params) => connection.query(sql, params), connection.dialect));
    } finally {
      await connection.close();
    }
  }

  /**
   * CodegenServiceImpl#getDatabaseTableList：表名、注释按 String#contains（区分大小写）过滤，再去掉该数据源已导入
   * （未删除）的表，表名精确相等才算。
   */
  async getDatabaseTableList(dataSourceConfigId: bigint, name: string | null, comment: string | null): Promise<DbTable[]> {
    const all = await this.withReader(dataSourceConfigId, (reader) => reader.listTables());
    const imported = new Set((await this.getCodegenTableList(dataSourceConfigId)).map((table) => table.tableName));
    return all.filter(
      (table) =>
        (name === null || name === '' || table.name.includes(name)) &&
        (comment === null || comment === '' || table.comment.includes(comment)) &&
        !imported.has(table.name),
    );
  }

  /**
   * CodegenServiceImpl#createCodegenList：整个请求一个事务，逐张导入，任一张失败全部回滚。表结构先在事务外读完（主库与
   * 本服务共用连接池，事务里再取连接可能互相等待），按原顺序处理时再报读取错误。
   */
  async createCodegenList(operator: bigint | null, author: string | null, req: CodegenCreateListReqVO): Promise<bigint[]> {
    const dataSourceConfigId = req.dataSourceConfigId ?? 0n;
    const tableNames = req.tableNames ?? [];
    const reads: TableRead[] = [];
    if (tableNames.length > 0) {
      await this.withReader(dataSourceConfigId, async (reader) => {
        for (const tableName of tableNames) {
          try {
            if (tableName === null) {
              throw new SystemError('导入的表名为 null');
            }
            reads.push({ info: await reader.getTable(tableName), error: null });
          } catch (error) {
            reads.push({ info: null, error });
            break; // 之后的表不会被处理到
          }
        }
      });
    }
    return transaction(this.dataSource, async (manager) => {
      const ids: bigint[] = [];
      for (const read of reads) {
        if (read.error !== null) {
          throw read.error;
        }
        ids.push(await this.createCodegen(manager, operator, author, dataSourceConfigId, read.info));
      }
      return ids;
    });
  }

  /**
   * CodegenServiceImpl#createCodegen0：校验、查重后插入表与字段；表没有主键时把第一列设为主键（该列的增删改查默认值仍按
   * 非主键计算）。
   */
  private async createCodegen(
    manager: EntityManager,
    operator: bigint | null,
    author: string | null,
    dataSourceConfigId: bigint,
    read: DbTableInfo | null,
  ): Promise<bigint> {
    const info = validateTableInfo(read);
    const existing = await this.repository.selectTablesByName(manager, this.clock, info.name, dataSourceConfigId, 2);
    if (existing.length > 1) {
      // BaseMapperX#selectOne 查到多行时 MyBatis 抛 TooManyResultsException
      throw new SystemError(`表定义 ${info.name} 在数据源 ${dataSourceConfigId} 下有多行（selectOne 期望一行）`);
    }
    if (existing.length === 1) {
      throw exception(ErrorCodes.CODEGEN_TABLE_EXISTS);
    }
    const built = buildTable(info);
    const values: Record<string, unknown> = {
      data_source_config_id: dataSourceConfigId,
      scene: CodegenScene.ADMIN,
      table_name: built.tableName,
      table_comment: built.tableComment,
      module_name: built.moduleName,
      business_name: built.businessName,
      class_name: built.className,
      class_comment: built.classComment,
      template_type: built.templateType,
      front_type: CodegenFrontType.VUE3_ELEMENT_PLUS,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'author', author);
    const tableId = await this.repository.insertTable(manager, values);
    const columns = buildColumns(tableId, info.fields);
    if (!info.havePrimaryKey && columns[0] !== undefined) {
      columns[0].primaryKey = true;
    }
    await this.insertColumns(manager, operator, columns);
    return tableId;
  }

  private async insertColumns(manager: EntityManager, operator: bigint | null, columns: readonly BuiltColumn[]): Promise<void> {
    for (const column of columns) {
      const values: Record<string, unknown> = {
        table_id: column.tableId,
        column_name: column.columnName,
        data_type: column.dataType,
        column_comment: column.columnComment,
        nullable: bit(column.nullable),
        primary_key: bit(column.primaryKey),
        ordinal_position: column.ordinalPosition,
        java_type: column.javaType,
        java_field: column.javaField,
        create_operation: bit(column.createOperation),
        update_operation: bit(column.updateOperation),
        list_operation: bit(column.listOperation),
        list_operation_condition: column.listOperationCondition,
        list_operation_result: bit(column.listOperationResult),
        html_type: column.htmlType,
        ...insertAudit(this.now(), operator),
      };
      setIfNotNull(values, 'example', column.example);
      await this.repository.insertColumn(manager, values);
    }
  }

  /**
   * CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById（null 字段不更新）
   * 更新表与各字段。字段不校验是否属于该表，编号为 null 的字段不更新。
   */
  updateCodegen(operator: bigint | null, req: CodegenUpdateReqVO): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      const { table } = req;
      const found = await this.repository.selectTableById(manager, this.clock, table.id);
      if (found === null) {
        throw exception(ErrorCodes.CODEGEN_TABLE_NOT_EXISTS);
      }
      if (table.templateType === CodegenTemplateType.SUB) {
        if ((await this.repository.selectTableById(manager, this.clock, table.masterTableId)) === null) {
          throw exception(ErrorCodes.CODEGEN_MASTER_TABLE_NOT_EXISTS, javaNullable(table.masterTableId));
        }
        let matched = false;
        for (const column of req.columns) {
          if (column === null || column.id === null) {
            // column.getId().equals(...) 遇到 null 成员或 null 编号时 NPE
            throw new SystemError('子表关联字段校验时字段或字段编号为 null');
          }
          if (column.id === table.subJoinColumnId) {
            matched = true;
            break;
          }
        }
        if (!matched) {
          throw exception(ErrorCodes.CODEGEN_SUB_COLUMN_NOT_EXISTS, javaNullable(table.subJoinColumnId));
        }
      }
      const tableValues: Record<string, unknown> = updateAudit(this.now(), operator);
      setIfNotNull(tableValues, 'scene', table.scene);
      setIfNotNull(tableValues, 'table_name', table.tableName);
      setIfNotNull(tableValues, 'table_comment', table.tableComment);
      setIfNotNull(tableValues, 'remark', table.remark);
      setIfNotNull(tableValues, 'module_name', table.moduleName);
      setIfNotNull(tableValues, 'business_name', table.businessName);
      setIfNotNull(tableValues, 'class_name', table.className);
      setIfNotNull(tableValues, 'class_comment', table.classComment);
      setIfNotNull(tableValues, 'author', table.author);
      setIfNotNull(tableValues, 'template_type', table.templateType);
      setIfNotNull(tableValues, 'front_type', table.frontType);
      setIfNotNull(tableValues, 'parent_menu_id', table.parentMenuId);
      setIfNotNull(tableValues, 'master_table_id', table.masterTableId);
      setIfNotNull(tableValues, 'sub_join_column_id', table.subJoinColumnId);
      setIfNotNull(tableValues, 'sub_join_many', table.subJoinMany === null ? null : bit(table.subJoinMany));
      setIfNotNull(tableValues, 'tree_parent_column_id', table.treeParentColumnId);
      setIfNotNull(tableValues, 'tree_name_column_id', table.treeNameColumnId);
      await this.repository.updateTableById(manager, found.id, tableValues);
      // BeanUtils.toBean(List)：CollectionUtils#convertList 滤掉 null 成员
      for (const column of req.columns) {
        if (column === null || column.id === null) {
          continue;
        }
        const values: Record<string, unknown> = updateAudit(this.now(), operator);
        setIfNotNull(values, 'table_id', column.tableId);
        setIfNotNull(values, 'column_name', column.columnName);
        setIfNotNull(values, 'data_type', column.dataType);
        setIfNotNull(values, 'column_comment', column.columnComment);
        setIfNotNull(values, 'nullable', column.nullable === null ? null : bit(column.nullable));
        setIfNotNull(values, 'primary_key', column.primaryKey === null ? null : bit(column.primaryKey));
        setIfNotNull(values, 'ordinal_position', column.ordinalPosition);
        setIfNotNull(values, 'java_type', column.javaType);
        setIfNotNull(values, 'java_field', column.javaField);
        setIfNotNull(values, 'dict_type', column.dictType);
        setIfNotNull(values, 'example', column.example);
        setIfNotNull(values, 'create_operation', column.createOperation === null ? null : bit(column.createOperation));
        setIfNotNull(values, 'update_operation', column.updateOperation === null ? null : bit(column.updateOperation));
        setIfNotNull(values, 'list_operation', column.listOperation === null ? null : bit(column.listOperation));
        setIfNotNull(values, 'list_operation_condition', column.listOperationCondition);
        setIfNotNull(values, 'list_operation_result', column.listOperationResult === null ? null : bit(column.listOperationResult));
        setIfNotNull(values, 'html_type', column.htmlType);
        await this.repository.updateColumnById(manager, column.id, values);
      }
    });
  }

  /**
   * CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、已导入字段从 1 起，
   * 所以已有字段每次都判为修改（全部删除后按库重建），与 Java 相同。
   */
  async syncCodegenFromDB(operator: bigint | null, tableId: bigint): Promise<void> {
    const table = await this.repository.selectTableById(this.manager, this.clock, tableId);
    if (table === null) {
      throw exception(ErrorCodes.CODEGEN_TABLE_NOT_EXISTS);
    }
    const info = validateTableInfo(await this.withReader(table.dataSourceConfigId, (reader) => reader.getTable(table.tableName)));
    await transaction(this.dataSource, async (manager) => {
      const existing = await this.repository.selectColumns(manager, this.clock, tableId);
      const byName = new Map<string, CodegenColumn>();
      for (const column of existing) {
        if (!byName.has(column.columnName)) {
          byName.set(column.columnName, column); // convertMap 重复键保留第一个
        }
      }
      const modified = new Set<string>();
      const dbNames = new Set<string>();
      info.fields.forEach((field, index) => {
        dbNames.add(field.name);
        const column = byName.get(field.name);
        if (column === undefined) {
          return;
        }
        const same =
          field.jdbcType === column.dataType &&
          field.nullable === column.nullable &&
          field.keyFlag === column.primaryKey &&
          field.comment === column.columnComment;
        if (!same || column.ordinalPosition !== index) {
          modified.add(field.name);
        }
      });
      const deleteIds = existing.filter((column) => !dbNames.has(column.columnName) || modified.has(column.columnName)).map((column) => column.id);
      const added = info.fields.filter((field) => !byName.has(field.name) || modified.has(field.name));
      if (added.length === 0 && deleteIds.length === 0) {
        throw exception(ErrorCodes.CODEGEN_SYNC_NONE_CHANGE);
      }
      await this.insertColumns(manager, operator, buildColumns(tableId, added));
      if (deleteIds.length > 0) {
        await this.repository.deleteColumnsByIds(manager, deleteIds, updateAudit(this.now(), operator));
      }
    });
  }

  /**
   * CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id 条件删除
   * （MyBatis-Plus delete(wrapper) 的逻辑删除只改 deleted）。
   */
  deleteCodegen(operator: bigint | null, tableId: bigint): Promise<void> {
    return transaction(this.dataSource, async (manager) => {
      if ((await this.repository.selectTableById(manager, this.clock, tableId)) === null) {
        throw exception(ErrorCodes.CODEGEN_TABLE_NOT_EXISTS);
      }
      await this.repository.deleteTableByIds(manager, [tableId], updateAudit(this.now(), operator));
      await this.repository.deleteColumnsByTableIds(manager, [tableId]);
    });
  }

  /**
   * CodegenServiceImpl#deleteCodegenList：不校验是否存在；表定义 deleteByIds，字段按 table_id IN 删除。null 成员匹配
   * 不到行；空集合（`tableIds=`）时 deleteByIds 不执行，随后按 `table_id IN ()` 删除字段的 SQL 语法错误，按系统异常。
   */
  async deleteCodegenList(operator: bigint | null, ids: LongList): Promise<void> {
    if (ids.empty) {
      throw new SystemError('代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误');
    }
    if (ids.values.length === 0) {
      return; // 只有 null 成员：两条 SQL 都匹配不到行
    }
    await transaction(this.dataSource, async (manager) => {
      await this.repository.deleteTableByIds(manager, ids.values, updateAudit(this.now(), operator));
      await this.repository.deleteColumnsByTableIds(manager, ids.values);
    });
  }

  /** CodegenTableMapper#selectListByDataSourceConfigId。 */
  getCodegenTableList(dataSourceConfigId: bigint): Promise<CodegenTable[]> {
    return this.repository.selectTableList(this.manager, this.clock, dataSourceConfigId);
  }

  getCodegenTablePage(req: CodegenTablePageQuery): Promise<PageResult<CodegenTable>> {
    return this.repository.selectTablePage(this.manager, this.clock, req);
  }

  getCodegenTable(id: bigint): Promise<CodegenTable | null> {
    return this.repository.selectTableById(this.manager, this.clock, id);
  }

  getCodegenColumnList(tableId: bigint): Promise<CodegenColumn[]> {
    return this.repository.selectColumns(this.manager, this.clock, tableId);
  }

  /**
   * CodegenServiceImpl#generationCodes：校验表与字段存在、主表的子表与关联字段，取数据源的数据库类型，再生成代码
   * （engine.ts）。数据源不存在时 Java 取 getUrl 空指针，按系统异常。不支持的前端类型（非 Vue3 Element Plus）与未知模板类型在这些校验之后返回
   * 「功能未实现」。重复的 Java 属性名同 Java 照常生成（生成物编译不过，模块说明里写明，见 templates-node.ts）。
   */
  async generationCodes(tableId: bigint): Promise<GenFile[]> {
    const table = await this.getCodegenTable(tableId);
    if (table === null) {
      throw exception(ErrorCodes.CODEGEN_TABLE_NOT_EXISTS);
    }
    const columns = await this.getCodegenColumnList(tableId);
    if (columns.length === 0) {
      throw exception(ErrorCodes.CODEGEN_COLUMN_NOT_EXISTS);
    }
    let subTables: CodegenTable[] = [];
    // 主子表：子表及其字段交给引擎（initBindingMap 的 subTables、subColumnsList）
    const subs: Array<{ table: CodegenTable; columns: CodegenColumn[] }> = [];
    if (isMasterTemplate(table.templateType)) {
      subTables = await this.repository.selectSubTables(this.manager, this.clock, tableId);
      if (subTables.length === 0) {
        throw exception(ErrorCodes.CODEGEN_MASTER_GENERATION_FAIL_NO_SUB_TABLE);
      }
      for (const sub of subTables) {
        const subColumns = await this.getCodegenColumnList(sub.id);
        if (!subColumns.some((column) => column.id === sub.subJoinColumnId)) {
          throw exception(ErrorCodes.CODEGEN_SUB_COLUMN_NOT_EXISTS, sub.id);
        }
        subs.push({ table: sub, columns: subColumns });
      }
    }
    const config = await this.dataSources.getDataSourceConfig(table.dataSourceConfigId);
    if (config === null) {
      throw new SystemError(`数据源(${table.dataSourceConfigId}) 不存在，无法取数据库类型`);
    }
    if (subTables.length > 0) {
      validateMasterSymbols(table, columns, subTables);
    }
    try {
      return execute(dbTypeOfUrl(config.url), table, columns, subs);
    } catch (error) {
      if (error instanceof UnsupportedTemplateError) {
        throw exception(GlobalErrorCodes.NOT_IMPLEMENTED);
      }
      throw error;
    }
  }
}
