import { Field, inEnum, Initial, notNull } from '../../framework/web/binding/dto.js';

/** PermissionAssignRoleMenuReqVO：menuIds 缺省为空集合（Collections.emptySet()），显式 null 时为 null。 */
export class PermissionAssignRoleMenuReqVO {
  @Field('long', notNull('角色编号不能为空'))
  roleId!: bigint | null;

  @Initial(() => [])
  @Field('longSet')
  menuIds!: Array<bigint | null> | null;
}

/** PermissionAssignRoleDataScopeReqVO。 */
export class PermissionAssignRoleDataScopeReqVO {
  @Field('long', notNull('角色编号不能为空'))
  roleId!: bigint | null;

  @Field('integer', notNull('数据范围不能为空'), inEnum([1, 2, 3, 4, 5], '数据范围必须是 [1, 2, 3, 4, 5]'))
  dataScope!: number | null;

  @Initial(() => [])
  @Field('longSet')
  dataScopeDeptIds!: Array<bigint | null> | null;
}

/** PermissionAssignUserRoleReqVO。 */
export class PermissionAssignUserRoleReqVO {
  @Field('long', notNull('用户编号不能为空'))
  userId!: bigint | null;

  @Initial(() => [])
  @Field('longSet')
  roleIds!: Array<bigint | null> | null;
}
