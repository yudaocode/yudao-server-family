/**
 * 通知公告（NoticeServiceImpl）。推送（/system/notice/push）依赖 WebSocket、SSE 连接，在长连接阶段实现。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../enums/error-code.js';
import type { NoticeSaveReqVO } from './notice.dto.js';
import { type Notice, type NoticePageQuery, NoticeRepository } from './notice.repository.js';

@Injectable()
export class NoticeService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(NoticeRepository) private readonly repository: NoticeRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /**
   * NoticeServiceImpl#createNotice：请求里的字段照写（BeanUtils.toBean 后 insert，含 id）；status 为 null 时不写、取列默认值 0；
   * content 为 null 时 Java 插入违反 NOT NULL（列没有默认值），按系统异常。
   */
  async createNotice(ts: TenantScope, operator: bigint | null, req: NoticeSaveReqVO): Promise<bigint> {
    if (req.content === null) {
      throw new SystemError('system_notice.content 不能为 null');
    }
    const values: Record<string, unknown> = {
      title: req.title,
      type: req.type,
      content: req.content,
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'status', req.status);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, ts, values));
  }

  /** NoticeServiceImpl#updateNotice：id 为 null 时跳过存在校验，updateById 也不更新任何行；只写非 null 的字段。 */
  async updateNotice(ts: TenantScope, operator: bigint | null, req: NoticeSaveReqVO): Promise<void> {
    if (req.id === null) {
      return;
    }
    await this.validateNoticeExists(ts, req.id);
    const values: Record<string, unknown> = {
      title: req.title,
      type: req.type,
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'content', req.content);
    setIfNotNull(values, 'status', req.status);
    await this.repository.updateById(this.manager, ts, req.id, values);
  }

  /** NoticeServiceImpl#deleteNotice：deleteById，填充 updater 与 update_time。 */
  async deleteNotice(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validateNoticeExists(ts, id);
    await this.repository.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** NoticeServiceImpl#deleteNoticeList：deleteByIds，不校验是否存在；null 成员匹配不到行。 */
  async deleteNoticeList(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ts, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  /** NoticeServiceImpl#getNotice。 */
  getNotice(ts: TenantScope, id: bigint): Promise<Notice | null> {
    return this.repository.selectById(this.manager, ts, this.clock, id);
  }

  /** NoticeServiceImpl#getNoticePage。 */
  getNoticePage(ts: TenantScope, req: NoticePageQuery): Promise<PageResult<Notice>> {
    return this.repository.selectPage(this.manager, ts, this.clock, req);
  }

  private async validateNoticeExists(ts: TenantScope, id: bigint): Promise<void> {
    if ((await this.getNotice(ts, id)) === null) {
      throw exception(ErrorCodes.NOTICE_NOT_FOUND);
    }
  }
}
