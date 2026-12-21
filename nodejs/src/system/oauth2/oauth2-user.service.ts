/**
 * OAuth2 用户接口（OAuth2UserController 的方法体）：按访问令牌的 scope 读取、更新登录用户的基本信息。
 */
import { Inject, Injectable } from '@nestjs/common';

import type { DataPermissionScope } from '../../framework/datapermission/data-permission.js';
import { exception, GlobalErrorCodes, SystemError } from '../../framework/common/exception/service-exception.js';
import { isVisiting, type LoginUser } from '../../framework/security/login-user.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { DeptService } from '../dept/dept.service.js';
import { PostService } from '../post/post.service.js';
import { AdminUserService } from '../user/admin-user.service.js';
import { UserProfileUpdateReqVO } from '../user/user.dto.js';
import type { OAuth2UserInfoRespVO, OAuth2UserUpdateReqVO } from './oauth2-user.dto.js';

/**
 * `@PreAuthorize("@ss.hasScope('...')")`（SecurityFrameworkServiceImpl#hasScope）：访问令牌的 scopes 包含该 scope；
 * 正在切换访问其它租户时放行（skipPermissionCheck）；没有 scope 报 403「没有该操作权限」。
 */
export function requireScope(user: LoginUser | null, scope: string): void {
  if (user === null) {
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
  if (isVisiting(user)) {
    return;
  }
  if (!user.scopes.includes(scope)) {
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
}

@Injectable()
export class OAuth2UserService {
  constructor(
    @Inject(AdminUserService) private readonly users: AdminUserService,
    @Inject(DeptService) private readonly depts: DeptService,
    @Inject(PostService) private readonly posts: PostService,
  ) {}

  /**
   * getUserInfo：用户基本信息，有部门编号时带部门（部门查不到为 null），有岗位时带岗位。登录用户查不到（如客户端模式的
   * 用户编号 0）时 Java 抛 NullPointerException，按系统异常。
   */
  async getUserInfo(ts: TenantScope, ds: DataPermissionScope, userId: bigint): Promise<OAuth2UserInfoRespVO> {
    const user = await this.users.getUser(ts, ds, userId);
    if (user === null) {
      throw new SystemError(`OAuth2 登录用户 ${userId} 不存在`);
    }
    let dept: OAuth2UserInfoRespVO['dept'] = null;
    if (user.deptId !== null) {
      const found = await this.depts.getDept(ts, ds, user.deptId);
      dept = found === null ? null : { id: found.id, name: found.name };
    }
    let posts: OAuth2UserInfoRespVO['posts'] = null;
    if (user.postIds !== null && user.postIds.length > 0) {
      posts = (await this.posts.getPostList(ts, user.postIds)).map((post) => ({ id: post.id, name: post.name }));
    }
    return {
      id: user.id,
      username: user.username,
      nickname: user.nickname,
      email: user.email,
      mobile: user.mobile,
      sex: user.sex,
      avatar: user.avatar,
      dept,
      posts,
    };
  }

  /** updateUserInfo：复用个人中心的更新（AdminUserService#updateUserProfile），头像不更新。 */
  updateUserInfo(ts: TenantScope, ds: DataPermissionScope, userId: bigint, req: OAuth2UserUpdateReqVO): Promise<void> {
    const profile = Object.assign(new UserProfileUpdateReqVO(), {
      nickname: req.nickname,
      email: req.email,
      mobile: req.mobile,
      sex: req.sex,
      avatar: null,
    });
    return this.users.updateUserProfile(ts, ds, userId, profile);
  }
}
