import { Field, length, notBlank, notEmpty, notNull } from '../../framework/web/binding/dto.js';
import type { Config } from './config.repository.js';

/** 校验注解与文案取自 Java ConfigSaveReqVO。 */
export class ConfigSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('参数分组不能为空'), length(0, 50, '参数名称不能超过 50 个字符'))
  category!: string | null;

  @Field('string', notBlank('参数名称不能为空'), length(0, 100, '参数名称不能超过 100 个字符'))
  name!: string | null;

  @Field('string', notBlank('参数键名长度不能为空'), length(0, 100, '参数键名长度不能超过 100 个字符'))
  key!: string | null;

  @Field('string', notBlank('参数键值不能为空'), length(0, 500, '参数键值长度不能超过 500 个字符'))
  value!: string | null;

  @Field('boolean', notNull('是否可见不能为空'))
  visible!: boolean | null;

  @Field('string')
  remark!: string | null;
}

/** ConfigRespVO（字段顺序同 Java；ConfigConvert 把 configKey 映射为 key）。 */
export interface ConfigRespVO {
  id: bigint;
  category: string;
  name: string;
  key: string;
  value: string;
  type: number;
  visible: boolean;
  remark: string | null;
  createTime: Date;
}

export function configResp(row: Config): ConfigRespVO {
  return {
    id: row.id,
    category: row.category,
    name: row.name,
    key: row.configKey,
    value: row.value,
    type: row.type,
    visible: row.visible,
    remark: row.remark,
    createTime: row.createTime,
  };
}
