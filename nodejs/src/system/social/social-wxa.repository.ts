/** 订阅消息用到的社交绑定查询（SocialUserBindMapper#selectByUserIdAndUserTypeAndSocialType）。表继承 BaseDO 而未标 @TenantIgnore，按租户隔离。 */
import { Injectable } from '@nestjs/common';
import type { EntityManager } from 'typeorm';

import { notDeleted, sqlValue, toBigInt } from '../../framework/db/columns.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import { Tables } from '../entity/tables.js';

@Injectable()
export class SocialWxaRepository {
  /** selectOne：用户在该平台的绑定，多于一行时按系统异常（Java TooManyResultsException）。返回社交用户编号。 */
  async selectOneBindSocialUserId(
    manager: EntityManager,
    ts: TenantScope,
    userId: bigint,
    userType: number,
    socialType: number,
  ): Promise<bigint | null> {
    const rows = await notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.SOCIAL_USER_BIND, 'b'), ts, 'b'), 'b')
      .select(['b.social_user_id AS social_user_id'])
      .andWhere('b.user_id = :userId AND b.user_type = :userType AND b.social_type = :socialType', {
        userId: sqlValue(userId),
        userType,
        socialType,
      })
      .limit(2)
      .getRawMany<Record<string, unknown>>();
    if (rows.length > 1) {
      throw new SystemError('社交绑定 有多行');
    }
    const row = rows[0];
    return row === undefined ? null : toBigInt(row.social_user_id);
  }
}
