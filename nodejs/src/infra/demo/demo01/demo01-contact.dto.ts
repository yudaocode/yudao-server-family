import { Field, notEmpty, notNull } from '../../../framework/web/binding/dto.js';
import type { DateTimeInput } from '../../../framework/web/json/json-decode.js';
import type { Demo01Contact } from './demo01-contact.repository.js';

/** 校验注解与文案取自 Java Demo01ContactSaveReqVO。 */
export class Demo01ContactSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('名字不能为空'))
  name!: string | null;

  @Field('integer', notNull('性别不能为空'))
  sex!: number | null;

  @Field('dateTime', notNull('出生年不能为空'))
  birthday!: DateTimeInput | null;

  @Field('string', notEmpty('简介不能为空'))
  description!: string | null;

  @Field('string')
  avatar!: string | null;
}

/** Demo01ContactRespVO（字段顺序同 Java）。 */
export interface Demo01ContactRespVO {
  id: bigint;
  name: string;
  sex: number;
  birthday: Date;
  description: string;
  avatar: string | null;
  createTime: Date;
}

export function demo01ContactResp(row: Demo01Contact): Demo01ContactRespVO {
  return {
    id: row.id,
    name: row.name,
    sex: row.sex,
    birthday: row.birthday,
    description: row.description,
    avatar: row.avatar,
    createTime: row.createTime,
  };
}
