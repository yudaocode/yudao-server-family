import { Field, inEnum, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { DictData, DictType } from './dict.repository.js';

/** 校验注解与文案取自 Java DictTypeSaveReqVO。 */
export class DictTypeSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('字典名称不能为空'), length(0, 100, '字典类型名称长度不能超过100个字符'))
  name!: string | null;

  @Field('string', notNull('字典类型不能为空'), length(0, 100, '字典类型类型长度不能超过 100 个字符'))
  type!: string | null;

  @Field('integer', notNull('状态不能为空'))
  status!: number | null;

  @Field('string')
  remark!: string | null;
}

/** DictTypeRespVO（字段顺序同 Java）。 */
export interface DictTypeRespVO {
  id: bigint;
  name: string;
  type: string;
  status: number;
  remark: string | null;
  createTime: Date;
}

export function dictTypeResp(row: DictType): DictTypeRespVO {
  return { id: row.id, name: row.name, type: row.type, status: row.status, remark: row.remark, createTime: row.createTime };
}

/** DictTypeSimpleRespVO。 */
export interface DictTypeSimpleRespVO {
  id: bigint;
  name: string;
  type: string;
}

export function dictTypeSimple(row: DictType): DictTypeSimpleRespVO {
  return { id: row.id, name: row.name, type: row.type };
}

/** 校验注解与文案取自 Java DictDataSaveReqVO。 */
export class DictDataSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('integer', notNull('显示顺序不能为空'))
  sort!: number | null;

  @Field('string', notBlank('字典标签不能为空'), length(0, 100, '字典标签长度不能超过100个字符'))
  label!: string | null;

  @Field('string', notBlank('字典键值不能为空'), length(0, 100, '字典键值长度不能超过100个字符'))
  value!: string | null;

  @Field('string', notBlank('字典类型不能为空'), length(0, 100, '字典类型长度不能超过100个字符'))
  dictType!: string | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '修改状态必须是 [0, 1]'))
  status!: number | null;

  @Field('string')
  colorType!: string | null;

  @Field('string')
  cssClass!: string | null;

  @Field('string')
  remark!: string | null;
}

/** DictDataRespVO（字段顺序同 Java）。 */
export interface DictDataRespVO {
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

export function dictDataResp(row: DictData): DictDataRespVO {
  return {
    id: row.id,
    sort: row.sort,
    label: row.label,
    value: row.value,
    dictType: row.dictType,
    status: row.status,
    colorType: row.colorType,
    cssClass: row.cssClass,
    remark: row.remark,
    createTime: row.createTime,
  };
}

/** DictDataSimpleRespVO。 */
export interface DictDataSimpleRespVO {
  dictType: string;
  value: string;
  label: string;
  colorType: string | null;
  cssClass: string | null;
}

export function dictDataSimple(row: DictData): DictDataSimpleRespVO {
  return { dictType: row.dictType, value: row.value, label: row.label, colorType: row.colorType, cssClass: row.cssClass };
}
