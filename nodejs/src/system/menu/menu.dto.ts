import { Field, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { MenuRow } from './menu.repository.js';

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
