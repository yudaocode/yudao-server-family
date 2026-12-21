import { Field, notEmpty, notNull } from '../../../framework/web/binding/dto.js';
import type { Demo02Category } from './demo02-category.repository.js';

/** 校验注解与文案取自 Java Demo02CategorySaveReqVO。 */
export class Demo02CategorySaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('名字不能为空'))
  name!: string | null;

  @Field('long', notNull('父级编号不能为空'))
  parentId!: bigint | null;
}

/** Demo02CategoryRespVO（字段顺序同 Java）。 */
export interface Demo02CategoryRespVO {
  id: bigint;
  name: string;
  parentId: bigint;
  createTime: Date;
}

export function demo02CategoryResp(row: Demo02Category): Demo02CategoryRespVO {
  return { id: row.id, name: row.name, parentId: row.parentId, createTime: row.createTime };
}
