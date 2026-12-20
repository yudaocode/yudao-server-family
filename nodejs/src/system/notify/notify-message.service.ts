/**
 * 站内信消息（NotifyMessageServiceImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import {
  type NotifyMessage,
  type NotifyMessageMyPageQuery,
  type NotifyMessagePageQuery,
  NotifyMessageRepository,
} from './notify-message.repository.js';

@Injectable()
export class NotifyMessageService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(NotifyMessageRepository) private readonly repository: NotifyMessageRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** NotifyMessageServiceImpl#getNotifyMessage。 */
  getNotifyMessage(ts: TenantScope, id: bigint): Promise<NotifyMessage | null> {
    return this.repository.selectById(this.manager, ts, this.clock, id);
  }

  /** NotifyMessageServiceImpl#getNotifyMessagePage。 */
  getNotifyMessagePage(ts: TenantScope, req: NotifyMessagePageQuery): Promise<PageResult<NotifyMessage>> {
    return this.repository.selectPage(this.manager, ts, this.clock, req);
  }

  /** NotifyMessageServiceImpl#getMyMyNotifyMessagePage。 */
  getMyNotifyMessagePage(ts: TenantScope, req: NotifyMessageMyPageQuery, userId: bigint, userType: number): Promise<PageResult<NotifyMessage>> {
    return this.repository.selectMyPage(this.manager, ts, this.clock, req, userId, userType);
  }

  /**
   * NotifyMessageMapper#selectUnreadListByUserIdAndUserType（BaseMapperX#selectListLimitN）：size 为负数时抛
   * IllegalArgumentException（系统异常），为 0 时直接返回空列表。
   */
  async getUnreadNotifyMessageList(ts: TenantScope, userId: bigint, userType: number, size: number): Promise<NotifyMessage[]> {
    if (size < 0) {
      throw new SystemError('limit 不能为负数');
    }
    if (size === 0) {
      return [];
    }
    return this.repository.selectUnreadList(this.manager, ts, this.clock, userId, userType, size);
  }

  /** NotifyMessageServiceImpl#getUnreadNotifyMessageCount。 */
  getUnreadNotifyMessageCount(ts: TenantScope, userId: bigint, userType: number): Promise<bigint> {
    return this.repository.selectUnreadCount(this.manager, ts, userId, userType);
  }

  /**
   * NotifyMessageMapper#updateListRead(ids, userId, userType)：只改当前用户未读的消息；null 成员匹配不到行；
   * 填充 updater 与 update_time（update(entity, wrapper) 触发 updateFill）。
   */
  async updateNotifyMessageRead(ts: TenantScope, operator: bigint | null, ids: readonly bigint[], userId: bigint, userType: number): Promise<void> {
    await this.repository.updateRead(this.manager, ts, ids, userId, userType, this.readValues(operator));
  }

  /** NotifyMessageMapper#updateListRead(userId, userType)。 */
  async updateAllNotifyMessageRead(ts: TenantScope, operator: bigint | null, userId: bigint, userType: number): Promise<void> {
    await this.repository.updateRead(this.manager, ts, null, userId, userType, this.readValues(operator));
  }

  private readValues(operator: bigint | null): Record<string, unknown> {
    const now = this.clock.format(new Date());
    return { read_status: 1, read_time: now, ...updateAudit(now, operator) };
  }
}
