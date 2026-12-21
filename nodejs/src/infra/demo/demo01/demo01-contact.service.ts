/**
 * 示例联系人（Demo01ContactServiceImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { exception, SystemError } from '../../../framework/common/exception/service-exception.js';
import type { PageResult } from '../../../framework/common/pojo/page-result.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../../framework/db/columns.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import type { LongList } from '../../../framework/web/binding/request-params.js';
import { localTimeOrNull } from '../demo.common.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo01ContactSaveReqVO } from './demo01-contact.dto.js';
import { type Demo01Contact, type Demo01ContactPageQuery, Demo01ContactRepository } from './demo01-contact.repository.js';

@Injectable()
export class Demo01ContactService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(Demo01ContactRepository) private readonly repository: Demo01ContactRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** createDemo01Contact：BeanUtils.toBean 后 insert，null 字段不写，请求里的 id 照写（PostgreSQL 由序列覆盖）。 */
  async createDemo01Contact(ts: TenantScope, operator: bigint | null, req: Demo01ContactSaveReqVO): Promise<bigint> {
    const values: Record<string, unknown> = { ...insertAudit(this.clock.format(new Date()), operator) };
    this.putFields(values, req);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, ts, values));
  }

  /** updateDemo01Contact：先校验存在，再 updateById（只写非 null 的字段）。 */
  async updateDemo01Contact(ts: TenantScope, operator: bigint | null, req: Demo01ContactSaveReqVO): Promise<void> {
    const id = await this.validateDemo01ContactExists(ts, req.id);
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
    this.putFields(values, req);
    await this.repository.updateById(this.manager, ts, id, values);
  }

  /** deleteDemo01Contact。 */
  async deleteDemo01Contact(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validateDemo01ContactExists(ts, id);
    await this.repository.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** deleteDemo0iContactList（Java 方法名笔误）：每个编号都要存在，否则 DEMO01_CONTACT_NOT_EXISTS。 */
  async deleteDemo01ContactList(ts: TenantScope, operator: bigint | null, ids: LongList): Promise<void> {
    await this.validateDemo01ContactListExists(ts, ids);
    await this.repository.deleteByIds(this.manager, ts, ids.values, updateAudit(this.clock.format(new Date()), operator));
  }

  /** getDemo01Contact。 */
  getDemo01Contact(ts: TenantScope, id: bigint): Promise<Demo01Contact | null> {
    return this.repository.selectById(this.manager, ts, this.clock, id);
  }

  /** getDemo01ContactPage。 */
  getDemo01ContactPage(ts: TenantScope, req: Demo01ContactPageQuery): Promise<PageResult<Demo01Contact>> {
    return this.repository.selectPage(this.manager, ts, this.clock, req);
  }

  private putFields(values: Record<string, unknown>, req: Demo01ContactSaveReqVO): void {
    setIfNotNull(values, 'name', req.name);
    setIfNotNull(values, 'sex', req.sex);
    setIfNotNull(values, 'birthday', localTimeOrNull(req.birthday, this.clock));
    setIfNotNull(values, 'description', req.description);
    setIfNotNull(values, 'avatar', req.avatar);
  }

  /** validateDemo01ContactExists(Long)：selectById(null) 查不到，同样报不存在。 */
  private async validateDemo01ContactExists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getDemo01Contact(ts, id)) === null) {
      throw exception(DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS);
    }
    return id;
  }

  /**
   * validateDemo01ContactExists(List)：先 selectByIds（空集合时 MyBatis 生成 `IN ()`，按系统异常），查到的行数必须等于
   * 编号个数（重复编号、null 成员都会让行数不足）。
   */
  private async validateDemo01ContactListExists(ts: TenantScope, ids: LongList): Promise<void> {
    if (ids.empty) {
      throw new SystemError('Demo01ContactMapper#selectByIds 的编号集合为空（IN ()）');
    }
    const rows = await this.repository.selectByIds(this.manager, ts, this.clock, ids.values);
    if (ids.hasNull || rows.length === 0 || rows.length !== ids.values.length) {
      throw exception(DemoErrorCodes.DEMO01_CONTACT_NOT_EXISTS);
    }
  }
}
