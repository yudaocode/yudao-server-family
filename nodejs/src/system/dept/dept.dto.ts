import { email, Field, inEnum, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { Dept } from './dept.repository.js';

/** 校验注解与文案取自 Java DeptSaveReqVO。 */
export class DeptSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('部门名称不能为空'), length(0, 30, '部门名称长度不能超过 30 个字符'))
  name!: string | null;

  @Field('long')
  parentId!: bigint | null;

  @Field('integer', notNull('显示顺序不能为空'))
  sort!: number | null;

  @Field('long')
  leaderUserId!: bigint | null;

  @Field('string', length(0, 11, '联系电话长度不能超过11个字符'))
  phone!: string | null;

  @Field('string', email('邮箱格式不正确'), length(0, 50, '邮箱长度不能超过 50 个字符'))
  email!: string | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '修改状态必须是 [0, 1]'))
  status!: number | null;
}

/** DeptRespVO（字段顺序同 Java）。 */
export interface DeptRespVO {
  id: bigint;
  name: string;
  parentId: bigint;
  sort: number;
  leaderUserId: bigint | null;
  phone: string | null;
  email: string | null;
  status: number;
  createTime: Date;
}

export function deptResp(dept: Dept): DeptRespVO {
  return {
    id: dept.id,
    name: dept.name,
    parentId: dept.parentId,
    sort: dept.sort,
    leaderUserId: dept.leaderUserId,
    phone: dept.phone,
    email: dept.email,
    status: dept.status,
    createTime: dept.createTime,
  };
}

/** DeptSimpleRespVO。 */
export interface DeptSimpleRespVO {
  id: bigint;
  name: string;
  parentId: bigint;
}

export function deptSimple(dept: Dept): DeptSimpleRespVO {
  return { id: dept.id, name: dept.name, parentId: dept.parentId };
}
