import { Field, inEnum, Initial, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { MenuRow } from './menu.repository.js';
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

/** 校验注解与文案取自 Java MenuSaveVO。 */
export class MenuSaveVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('菜单名称不能为空'), length(0, 50, '菜单名称长度不能超过50个字符'))
  name!: string | null;

  @Field('string', length(0, 100, '个数必须在0和100之间'))
  permission!: string | null;

  @Field('integer', notNull('菜单类型不能为空'))
  type!: number | null;

  @Field('integer', notNull('显示顺序不能为空'))
  sort!: number | null;

  @Field('long', notNull('父菜单 ID 不能为空'))
  parentId!: bigint | null;

  @Field('string', length(0, 200, '路由地址不能超过200个字符'))
  path!: string | null;

  @Field('string')
  icon!: string | null;

  @Field('string', length(0, 200, '组件路径不能超过255个字符'))
  component!: string | null;

  @Field('string')
  componentName!: string | null;

  @Field('integer', notNull('状态不能为空'))
  status!: number | null;

  @Field('boolean')
  visible!: boolean | null;

  @Field('boolean')
  keepAlive!: boolean | null;

  @Field('boolean')
  alwaysShow!: boolean | null;
}

/** MenuRespVO（字段顺序同 Java）。 */
export interface MenuRespVO {
  id: bigint;
  name: string;
  permission: string;
  type: number;
  sort: number;
  parentId: bigint;
  path: string | null;
  icon: string | null;
  component: string | null;
  componentName: string | null;
  status: number;
  visible: boolean;
  keepAlive: boolean;
  alwaysShow: boolean;
  createTime: Date;
}

export function menuResp(menu: MenuRow): MenuRespVO {
  return {
    id: menu.id,
    name: menu.name,
    permission: menu.permission,
    type: menu.type,
    sort: menu.sort,
    parentId: menu.parentId,
    path: menu.path,
    icon: menu.icon,
    component: menu.component,
    componentName: menu.componentName,
    status: menu.status,
    visible: menu.visible,
    keepAlive: menu.keepAlive,
    alwaysShow: menu.alwaysShow,
    createTime: menu.createTime,
  };
}

/** MenuSimpleRespVO。 */
export interface MenuSimpleRespVO {
  id: bigint;
  name: string;
  parentId: bigint;
  type: number;
}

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
