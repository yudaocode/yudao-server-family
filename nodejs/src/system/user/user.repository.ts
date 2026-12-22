/**
 * system_users 的访问（AdminUserMapper）。表带 tenant_id，每个方法都要租户作用域。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { notDeleted, sqlValue } from '../../framework/db/columns.js';
import { lockRows } from '../../framework/db/where.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ADMIN_USER_COLUMNS, type AdminUser, selectColumns, Tables, toAdminUser } from '../entity/tables.js';

@Injectable()
export class UserRepository {
  private query(manager: EntityManager, scope: TenantScope) {
    const query = manager.createQueryBuilder().select(selectColumns('u', ADMIN_USER_COLUMNS)).from(Tables.USERS, 'u');
    return notDeleted(applyTenant(query, scope, 'u'), 'u');
  }

  /**
   * AdminUserMapper#selectByUsername（MyBatis-Plus selectOne）：同一租户下多于一行未删除的同名用户时按系统异常
   * （Java TooManyResultsException）。
   */
  async selectByUsername(manager: EntityManager, scope: TenantScope, username: string): Promise<AdminUser | null> {
    const rows = await this.query(manager, scope)
      .andWhere('u.username = :username', { username })
      .orderBy('u.id')
      .limit(2)
      .getRawMany<Record<string, unknown>>();
    if (rows.length > 1) {
      throw new SystemError(`租户 ${scope.toString()} 下有多个未删除的同名用户`);
    }
    return rows[0] ? toAdminUser(rows[0]) : null;
  }

  /**
   * AdminUserMapper#selectByMobile（MyBatis-Plus selectOne）：同一租户下多于一行未删除的同手机号用户时按系统异常
   * （Java TooManyResultsException）。
   */
  async selectByMobile(manager: EntityManager, scope: TenantScope, mobile: string): Promise<AdminUser | null> {
    const rows = await this.query(manager, scope)
      .andWhere('u.mobile = :mobile', { mobile })
      .orderBy('u.id')
      .limit(2)
      .getRawMany<Record<string, unknown>>();
    if (rows.length > 1) {
      throw new SystemError(`租户 ${scope.toString()} 下有多个未删除的同手机号用户`);
    }
    return rows[0] ? toAdminUser(rows[0]) : null;
  }

  /** AdminUserMapper#selectById。 */
  async selectById(manager: EntityManager, scope: TenantScope, id: bigint): Promise<AdminUser | null> {
    const row = await this.query(manager, scope)
      .andWhere('u.id = :id', { id: sqlValue(id) })
      .limit(1)
      .getRawOne<Record<string, unknown>>();
    return row ? toAdminUser(row) : null;
  }

  /** 签发令牌前在事务里对用户行加共享锁（FOR SHARE），与禁用、删除用户的写锁串行。 */
  async lockForToken(manager: EntityManager, scope: TenantScope, id: bigint): Promise<AdminUser | null> {
    const query = this.query(manager, scope).andWhere('u.id = :id', { id: sqlValue(id) });
    const row = await lockRows(query, 'share').getRawOne<Record<string, unknown>>();
    return row ? toAdminUser(row) : null;
  }

  /** 在事务里对用户行加排他锁（FOR UPDATE），社交绑定与禁用、删除用户串行。 */
  async lockForUpdate(manager: EntityManager, scope: TenantScope, id: bigint): Promise<AdminUser | null> {
    const row = await this.query(manager, scope)
      .andWhere('u.id = :id', { id: sqlValue(id) })
      .setLock('pessimistic_write')
      .getRawOne<Record<string, unknown>>();
    return row ? toAdminUser(row) : null;
  }

  /**
   * AdminUserServiceImpl#updateUserLogin：写 login_ip、login_date、update_time 与 updater（请求带有效登录令牌时为该用户，
   * 匿名为 NULL）。时间为服务端时区的本地时间文本。
   */
  async updateLogin(
    manager: EntityManager,
    scope: TenantScope,
    id: bigint,
    ip: string,
    operator: bigint | null,
    now: string,
  ): Promise<void> {
    // updateById：updater 是填充字段，匿名登录时写 NULL
    const values: Record<string, string | null> = {
      login_ip: ip,
      login_date: now,
      update_time: now,
      updater: operator === null ? null : operator.toString(),
    };
    const query = manager
      .createQueryBuilder()
      .update(Tables.USERS)
      .set(values)
      .where('id = :id', { id: sqlValue(id) });
    await notDeleted(applyTenant(query, scope)).execute();
  }
}
