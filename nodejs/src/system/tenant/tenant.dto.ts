import { Field, inEnum, length, notEmpty, notNull, pattern, type SelfChecking } from '../../framework/web/binding/dto.js';
import type { DateTimeInput } from '../../framework/web/json/json-decode.js';
import type { TenantPackageRow, TenantRow } from './tenant-admin.repository.js';

/** 校验注解与文案取自 Java TenantSaveReqVO；@AssertTrue isUsernameValid 对应 check()。 */
export class TenantSaveReqVO implements SelfChecking {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('租户名不能为空'))
  name!: string | null;

  @Field('string', notNull('联系人不能为空'))
  contactName!: string | null;

  @Field('string', pattern(/^(\d{11})?$/, '联系手机必须是 11 位数字'))
  contactMobile!: string | null;

  @Field('integer', notNull('租户状态'))
  status!: number | null;

  @Field('stringList')
  websites!: Array<string | null> | null;

  @Field('long', notNull('租户套餐编号不能为空'))
  packageId!: bigint | null;

  @Field('dateTime', notNull('过期时间不能为空'))
  expireTime!: DateTimeInput | null;

  @Field('integer', notNull('账号数量不能为空'))
  accountCount!: number | null;

  @Field('string', pattern(/[a-zA-Z0-9]{4,30}/, '用户账号由 数字、字母 组成'), length(4, 30, '用户账号长度为 4-30 个字符'))
  username!: string | null;

  @Field('string', length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;

  /** 创建时（id 为 null）账号、密码都不能为空（ObjectUtil.isAllNotEmpty）。 */
  check(): string | null {
    const empty = (value: string | null): boolean => value === null || value === '';
    return this.id === null && (empty(this.username) || empty(this.password)) ? '用户账号、密码不能为空' : null;
  }
}

/** TenantRespVO（字段顺序同 Java）。 */
export interface TenantRespVO {
  id: bigint;
  name: string;
  contactName: string | null;
  contactMobile: string | null;
  status: number | null;
  websites: string[] | null;
  packageId: bigint | null;
  expireTime: Date | null;
  accountCount: number | null;
  createTime: Date | null;
}

export function tenantResp(row: TenantRow): TenantRespVO {
  return {
    id: row.id,
    name: row.name,
    contactName: row.contactName,
    contactMobile: row.contactMobile,
    status: row.status,
    websites: row.websites,
    packageId: row.packageId,
    expireTime: row.expireTime,
    accountCount: row.accountCount,
    createTime: row.createTime,
  };
}

/** 校验注解与文案取自 Java TenantPackageSaveReqVO。 */
export class TenantPackageSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('套餐名不能为空'))
  name!: string | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '状态必须是 [0, 1]'))
  status!: number | null;

  @Field('string')
  remark!: string | null;

  @Field('longSet', notNull('关联的菜单编号不能为空'))
  menuIds!: Array<bigint | null> | null;
}

/** TenantPackageRespVO（字段顺序同 Java）。 */
export interface TenantPackageRespVO {
  id: bigint;
  name: string;
  status: number;
  remark: string | null;
  /** 历史行的 null 成员原样返回（同 Java 的 JSON）。 */
  menuIds: Array<bigint | null> | null;
  createTime: Date;
}

export function packageResp(row: TenantPackageRow): TenantPackageRespVO {
  return {
    id: row.id,
    name: row.name,
    status: row.status,
    remark: row.remark,
    menuIds: row.menuIds,
    createTime: row.createTime,
  };
}

/** TenantPackageSimpleRespVO。 */
export interface TenantPackageSimpleRespVO {
  id: bigint;
  name: string;
}
