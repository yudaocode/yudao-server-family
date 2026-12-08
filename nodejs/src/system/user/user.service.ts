/**
 * 管理员用户服务（AdminUserServiceImpl）里登录纵切用到的部分。
 */
import { Inject, Injectable } from '@nestjs/common';
import { verify } from '@node-rs/bcrypt';
import { DataSource, type EntityManager } from 'typeorm';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { AdminUser } from '../entity/tables.js';
import { UserRepository } from './user.repository.js';

@Injectable()
export class UserService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(UserRepository) private readonly users: UserRepository,
  ) {}

  getUserByUsername(scope: TenantScope, username: string): Promise<AdminUser | null> {
    return this.users.selectByUsername(this.dataSource.manager, scope, username);
  }

  /** AdminUserServiceImpl#getUserByMobile；传入事务时在事务里读。 */
  getUserByMobile(scope: TenantScope, mobile: string, manager?: EntityManager): Promise<AdminUser | null> {
    return this.users.selectByMobile(manager ?? this.dataSource.manager, scope, mobile);
  }

  /** 按编号取用户；传入事务时在事务里读。 */
  getUser(scope: TenantScope, id: bigint, manager?: EntityManager): Promise<AdminUser | null> {
    return this.users.selectById(manager ?? this.dataSource.manager, scope, id);
  }

  /** 签发令牌前锁住用户行（调用方的事务里）。 */
  lockForToken(manager: EntityManager, scope: TenantScope, id: bigint): Promise<AdminUser | null> {
    return this.users.lockForToken(manager, scope, id);
  }

  /**
   * BCryptPasswordEncoder#matches：异步校验，不阻塞事件循环。哈希不符合 BCRYPT_PATTERN（`$2a$`、`$2b$`、`$2y$`
   * 或 `$2$`）时按不匹配处理（Spring 记 warn 并返回 false）。
   */
  async isPasswordMatch(raw: string, encoded: string): Promise<boolean> {
    if (!/^\$2[aby]?\$\d\d\$[./0-9A-Za-z]{53}/.test(encoded)) {
      return false;
    }
    try {
      return await verify(raw, encoded);
    } catch {
      return false;
    }
  }

  /** AdminUserServiceImpl#updateUserLogin。 */
  updateUserLogin(scope: TenantScope, id: bigint, ip: string, operator: bigint | null): Promise<void> {
    return this.users.updateLogin(this.dataSource.manager, scope, id, ip, operator, this.clock.format(new Date()));
  }
}
