import { Field, inEnum, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { RoleRow } from './role.repository.js';

/** 校验注解与文案取自 Java RoleSaveReqVO。 */
export class RoleSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('角色名称不能为空'), length(0, 30, '角色名称长度不能超过 30 个字符'))
  name!: string | null;

  @Field('string', notBlank('角色标志不能为空'), length(0, 100, '角色标志长度不能超过 100 个字符'))
  code!: string | null;

  @Field('integer', notNull('显示顺序不能为空'))
  sort!: number | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '状态必须是 [0, 1]'))
  status!: number | null;

  @Field('string', length(0, 500, '备注长度不能超过 500 个字符'))
  remark!: string | null;
}

/** RoleRespVO（字段顺序同 Java）。 */
export interface RoleRespVO {
  id: bigint;
  name: string;
  code: string;
  sort: number;
  status: number;
  type: number;
  remark: string | null;
  dataScope: number;
  dataScopeDeptIds: Array<bigint | null> | null;
  createTime: Date;
}

export function roleResp(role: RoleRow): RoleRespVO {
  return {
    id: role.id,
    name: role.name,
    code: role.code,
    sort: role.sort,
    status: role.status,
    type: role.type,
    remark: role.remark,
    dataScope: role.dataScope,
    dataScopeDeptIds: role.dataScopeDeptIds,
    createTime: role.createTime,
  };
}
