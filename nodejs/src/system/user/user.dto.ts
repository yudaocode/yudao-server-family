import { email, Field, inEnum, length, mobile, notBlank, notEmpty, notNull, pattern, type SelfChecking, url } from '../../framework/web/binding/dto.js';
import type { Dept } from '../dept/dept.repository.js';
import { deptSimple, type DeptSimpleRespVO } from '../dept/dept.dto.js';
import type { PostSimpleRespVO } from '../post/post.dto.js';
import type { AdminUserRow } from './admin-user.repository.js';

/** 校验注解与文案取自 Java UserSaveReqVO；@AssertTrue isPasswordValid 对应 check()。 */
export class UserSaveReqVO implements SelfChecking {
  @Field('long')
  id!: bigint | null;

  @Field(
    'string',
    notBlank('用户账号不能为空'),
    pattern(/[a-zA-Z0-9]{4,30}/, '用户账号由 数字、字母 组成'),
    length(4, 30, '用户账号长度为 4-30 个字符'),
  )
  username!: string | null;

  @Field('string', length(0, 30, '用户昵称长度不能超过30个字符'))
  nickname!: string | null;

  @Field('string')
  remark!: string | null;

  @Field('long')
  deptId!: bigint | null;

  @Field('longSet')
  postIds!: Array<bigint | null> | null;

  @Field('string', email('邮箱格式不正确'), length(0, 50, '邮箱长度不能超过 50 个字符'))
  email!: string | null;

  @Field('string', mobile('手机号格式不正确'))
  mobile!: string | null;

  @Field('integer')
  sex!: number | null;

  @Field('string')
  avatar!: string | null;

  @Field('string', length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;

  /** 创建时（id 为 null）密码不能为空。 */
  check(): string | null {
    return this.id === null && (this.password === null || this.password === '') ? '密码不能为空' : null;
  }
}

/** UserUpdatePasswordReqVO。 */
export class UserUpdatePasswordReqVO {
  @Field('long', notNull('用户编号不能为空'))
  id!: bigint | null;

  @Field('string', notEmpty('密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  password!: string | null;
}

/** UserUpdateStatusReqVO（status 另有 @InDict(common_status)，由 controller 查字典校验）。 */
export class UserUpdateStatusReqVO {
  @Field('long', notNull('角色编号不能为空'))
  id!: bigint | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '修改状态必须是 [0, 1]'))
  status!: number | null;
}

/** UserProfileUpdateReqVO。 */
export class UserProfileUpdateReqVO {
  @Field('string', length(0, 30, '用户昵称长度不能超过 30 个字符'))
  nickname!: string | null;

  @Field('string', email('邮箱格式不正确'), length(0, 50, '邮箱长度不能超过 50 个字符'))
  email!: string | null;

  @Field('string', length(11, 11, '手机号长度必须 11 位'))
  mobile!: string | null;

  @Field('integer')
  sex!: number | null;

  @Field('string', url('头像地址格式不正确'))
  avatar!: string | null;
}

/** UserProfileUpdatePasswordReqVO。 */
export class UserProfileUpdatePasswordReqVO {
  @Field('string', notEmpty('旧密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  oldPassword!: string | null;

  @Field('string', notEmpty('新密码不能为空'), length(4, 16, '密码长度为 4-16 位'))
  newPassword!: string | null;
}

/** UserRespVO（字段顺序同 Java）。 */
export interface UserRespVO {
  id: bigint;
  username: string;
  nickname: string;
  remark: string | null;
  deptId: bigint | null;
  deptName: string | null;
  postIds: bigint[] | null;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  avatar: string | null;
  status: number;
  loginIp: string | null;
  loginDate: Date | null;
  createTime: Date;
}

function deptNameOf(user: AdminUserRow, depts: ReadonlyMap<bigint, Dept>): string | null {
  return user.deptId === null ? null : (depts.get(user.deptId)?.name ?? null);
}

/** UserConvert#convert(user, dept)。 */
export function userResp(user: AdminUserRow, depts: ReadonlyMap<bigint, Dept>): UserRespVO {
  return {
    id: user.id,
    username: user.username,
    nickname: user.nickname,
    remark: user.remark,
    deptId: user.deptId,
    deptName: deptNameOf(user, depts),
    postIds: user.postIds,
    email: user.email,
    mobile: user.mobile,
    sex: user.sex,
    avatar: user.avatar,
    status: user.status,
    loginIp: user.loginIp,
    loginDate: user.loginDate,
    createTime: user.createTime,
  };
}

/** UserSimpleRespVO。 */
export interface UserSimpleRespVO {
  id: bigint;
  nickname: string;
  avatar: string | null;
  sex: number | null;
  deptId: bigint | null;
  deptName: string | null;
}

/** UserConvert#convertSimpleList 的单个元素。 */
export function userSimple(user: AdminUserRow, depts: ReadonlyMap<bigint, Dept>): UserSimpleRespVO {
  return {
    id: user.id,
    nickname: user.nickname,
    avatar: user.avatar,
    sex: user.sex,
    deptId: user.deptId,
    deptName: deptNameOf(user, depts),
  };
}

/** RoleSimpleRespVO。 */
export interface RoleSimpleRespVO {
  id: bigint;
  name: string;
}

/** UserProfileRespVO。 */
export interface UserProfileRespVO {
  id: bigint;
  username: string;
  nickname: string;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  avatar: string | null;
  loginIp: string | null;
  loginDate: Date | null;
  createTime: Date;
  roles: RoleSimpleRespVO[];
  dept: DeptSimpleRespVO | null;
  posts: PostSimpleRespVO[] | null;
}

export function profileResp(
  user: AdminUserRow,
  roles: RoleSimpleRespVO[],
  dept: Dept | null,
  posts: PostSimpleRespVO[] | null,
): UserProfileRespVO {
  return {
    id: user.id,
    username: user.username,
    nickname: user.nickname,
    email: user.email,
    mobile: user.mobile,
    sex: user.sex,
    avatar: user.avatar,
    loginIp: user.loginIp,
    loginDate: user.loginDate,
    createTime: user.createTime,
    roles,
    dept: dept === null ? null : deptSimple(dept),
    posts,
  };
}
