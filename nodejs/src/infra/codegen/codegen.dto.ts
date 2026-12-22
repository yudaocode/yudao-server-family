import { ApiProperty } from '@nestjs/swagger';

import { invalidParam } from '../../framework/common/exception/service-exception.js';
import { Field, notNull, pattern, type SelfChecking, validateDto } from '../../framework/web/binding/dto.js';
import type { JsonValue } from '../../framework/web/json/json-decode.js';
import { bindNestedList, bindNestedObject } from '../../framework/web/binding/request-body.js';
import { CodegenScene } from '../enums/codegen-scene.js';
import type { CodegenColumn, CodegenTable } from './codegen.repository.js';
import type { GenFile } from './engine/engine.js';
import type { DbTable } from './meta/meta.js';

/** 校验注解与文案取自 Java CodegenCreateListReqVO。 */
export class CodegenCreateListReqVO {
  @Field('long', notNull('数据源配置的编号不能为空'))
  dataSourceConfigId!: bigint | null;

  @Field('stringList', notNull('表名数组不能为空'))
  tableNames!: Array<string | null> | null;
}

const LOWER_NAME = /^[a-z][a-z0-9]*$/;

/** CodegenTableSaveReqVO。 */
export class CodegenTableSaveReqVO implements SelfChecking {
  @Field('long')
  id!: bigint | null;

  @Field('integer', notNull('导入类型不能为空'))
  scene!: number | null;

  @Field('string', notNull('表名称不能为空'))
  tableName!: string | null;

  @Field('string', notNull('表描述不能为空'))
  tableComment!: string | null;

  @Field('string')
  remark!: string | null;

  @Field('string', notNull('模块名不能为空'), pattern(LOWER_NAME, '模块名只能由小写字母和数字组成，且不能以数字开头'))
  moduleName!: string | null;

  @Field('string', notNull('业务名不能为空'), pattern(LOWER_NAME, '业务名只能由小写字母和数字组成，且不能以数字开头'))
  businessName!: string | null;

  @Field('string', notNull('类名称不能为空'), pattern(/^[A-Z][A-Za-z0-9]*$/, '类名称必须以大写字母开头，且只能由字母和数字组成'))
  className!: string | null;

  @Field('string', notNull('类描述不能为空'))
  classComment!: string | null;

  @Field('string', notNull('作者不能为空'))
  author!: string | null;

  @Field('integer', notNull('模板类型不能为空'))
  templateType!: number | null;

  @Field('integer', notNull('前端类型不能为空'))
  frontType!: number | null;

  @Field('long')
  parentMenuId!: bigint | null;

  @Field('long')
  masterTableId!: bigint | null;

  @Field('long')
  subJoinColumnId!: bigint | null;

  @Field('boolean')
  subJoinMany!: boolean | null;

  @Field('long')
  treeParentColumnId!: bigint | null;

  @Field('long')
  treeNameColumnId!: bigint | null;

  /**
   * @AssertTrue isParentMenuIdValid：管理后台场景必须选上级菜单。isSubValid、isTreeValid 把 Integer 与枚举对象比较，
   * 恒为通过，不校验。
   */
  check(): string | null {
    if (this.scene === CodegenScene.ADMIN && this.parentMenuId === null) {
      return '上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段';
    }
    return null;
  }
}

/** CodegenColumnSaveReqVO。 */
export class CodegenColumnSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('long', notNull('表编号不能为空'))
  tableId!: bigint | null;

  @Field('string', notNull('字段名不能为空'))
  columnName!: string | null;

  @Field('string', notNull('字段类型不能为空'))
  dataType!: string | null;

  @Field('string', notNull('字段描述不能为空'))
  columnComment!: string | null;

  @Field('boolean', notNull('是否允许为空不能为空'))
  nullable!: boolean | null;

  @Field('boolean', notNull('是否主键不能为空'))
  primaryKey!: boolean | null;

  @Field('integer', notNull('排序不能为空'))
  ordinalPosition!: number | null;

  @Field('string', notNull('Java 属性类型不能为空'))
  javaType!: string | null;

  @Field('string', notNull('Java 属性名不能为空'))
  javaField!: string | null;

  @Field('string')
  dictType!: string | null;

  @Field('string')
  example!: string | null;

  @Field('boolean', notNull('是否为 Create 创建操作的字段不能为空'))
  createOperation!: boolean | null;

  @Field('boolean', notNull('是否为 Update 更新操作的字段不能为空'))
  updateOperation!: boolean | null;

  @Field('boolean', notNull('是否为 List 查询操作的字段不能为空'))
  listOperation!: boolean | null;

  @Field('string', notNull('List 查询操作的条件类型不能为空'))
  listOperationCondition!: string | null;

  @Field('boolean', notNull('是否为 List 查询操作的返回字段不能为空'))
  listOperationResult!: boolean | null;

  @Field('string', notNull('显示类型不能为空'))
  htmlType!: string | null;
}

/** CodegenUpdateReqVO 的原始请求体：table、columns 是嵌套对象（@Valid @NotNull），由 {@link parseCodegenUpdate} 逐层解析。 */
export class CodegenUpdateBody {
  @ApiProperty({ type: CodegenTableSaveReqVO, required: true })
  @Field('any')
  table!: JsonValue | null;

  @ApiProperty({ type: CodegenColumnSaveReqVO, isArray: true, required: true })
  @Field('any')
  columns!: JsonValue | null;
}

/** 解析、校验后的 CodegenUpdateReqVO：columns 可以有 null 成员（@Valid 跳过），由 service 按 Java 的顺序处理。 */
export interface CodegenUpdateReqVO {
  table: CodegenTableSaveReqVO;
  columns: Array<CodegenColumnSaveReqVO | null>;
}

/**
 * 嵌套对象按同样的规则转换（类型错误带完整路径），再按 @Valid 校验：table、columns 非 null，table 的各字段与
 * @AssertTrue，columns 每个非 null 成员的各字段（多个违规时 Java 不保证取哪一条，这里按 table、columns 的顺序取第一条，
 * 同 Go）。null 成员留给 service：子表模板的关联字段校验遇到它 NPE，其余情况 BeanUtils.toBean（CollectionUtils#convertList
 * 过滤 null）后滤掉。
 */
export function parseCodegenUpdate(body: CodegenUpdateBody): CodegenUpdateReqVO {
  const table = body.table === null ? null : bindNestedObject(body.table, CodegenTableSaveReqVO, 'table');
  const columns = body.columns === null ? null : bindNestedList(body.columns, CodegenColumnSaveReqVO, 'columns');
  if (table === null) {
    throw invalidParam('表定义不能为空');
  }
  if (columns === null) {
    throw invalidParam('字段定义不能为空');
  }
  validateDto(table);
  for (const column of columns) {
    if (column !== null) {
      validateDto(column);
    }
  }
  return { table, columns };
}

/** DatabaseTableRespVO。 */
export interface DatabaseTableRespVO {
  name: string;
  comment: string;
}

export function databaseTableResp(table: DbTable): DatabaseTableRespVO {
  return { name: table.name, comment: table.comment };
}

/** CodegenTableRespVO（字段顺序同 Java）。 */
export interface CodegenTableRespVO {
  id: bigint;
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
  dataSourceConfigId: bigint;
  createTime: Date;
  updateTime: Date;
}

export function codegenTableResp(row: CodegenTable): CodegenTableRespVO {
  return {
    id: row.id,
    scene: row.scene,
    tableName: row.tableName,
    tableComment: row.tableComment,
    remark: row.remark,
    moduleName: row.moduleName,
    businessName: row.businessName,
    className: row.className,
    classComment: row.classComment,
    author: row.author,
    templateType: row.templateType,
    frontType: row.frontType,
    parentMenuId: row.parentMenuId,
    masterTableId: row.masterTableId,
    subJoinColumnId: row.subJoinColumnId,
    subJoinMany: row.subJoinMany,
    treeParentColumnId: row.treeParentColumnId,
    treeNameColumnId: row.treeNameColumnId,
    dataSourceConfigId: row.dataSourceConfigId,
    createTime: row.createTime,
    updateTime: row.updateTime,
  };
}

/** CodegenColumnRespVO（字段顺序同 Java）。 */
export interface CodegenColumnRespVO {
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

export function codegenColumnResp(row: CodegenColumn): CodegenColumnRespVO {
  return {
    id: row.id,
    tableId: row.tableId,
    columnName: row.columnName,
    dataType: row.dataType,
    columnComment: row.columnComment,
    nullable: row.nullable,
    primaryKey: row.primaryKey,
    ordinalPosition: row.ordinalPosition,
    javaType: row.javaType,
    javaField: row.javaField,
    dictType: row.dictType,
    example: row.example,
    createOperation: row.createOperation,
    updateOperation: row.updateOperation,
    listOperation: row.listOperation,
    listOperationCondition: row.listOperationCondition,
    listOperationResult: row.listOperationResult,
    htmlType: row.htmlType,
    createTime: row.createTime,
  };
}

/** CodegenDetailRespVO：表不存在时 table 为 null、columns 为空数组（BeanUtils.toBean(null) 为 null），不报错。 */
export interface CodegenDetailRespVO {
  table: CodegenTableRespVO | null;
  columns: CodegenColumnRespVO[];
}

/** CodegenPreviewRespVO。 */
export interface CodegenPreviewRespVO {
  filePath: string;
  code: string;
}

export function codegenPreviewResp(file: GenFile): CodegenPreviewRespVO {
  return { filePath: file.path, code: file.code };
}
