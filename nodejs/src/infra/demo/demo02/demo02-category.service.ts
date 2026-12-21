/**
 * 示例分类（Demo02CategoryServiceImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { exception } from '../../../framework/common/exception/service-exception.js';
import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../../framework/db/columns.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { DemoErrorCodes } from '../demo.error-code.js';
import type { Demo02CategorySaveReqVO } from './demo02-category.dto.js';
import {
  DEMO02_PARENT_ID_ROOT,
  type Demo02Category,
  type Demo02CategoryListQuery,
  Demo02CategoryRepository,
} from './demo02-category.repository.js';

/** Java 遍历父子分类时的上限 Short.MAX_VALUE。 */
const MAX_DEPTH = 32767;

@Injectable()
export class Demo02CategoryService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(Demo02CategoryRepository) private readonly repository: Demo02CategoryRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** createDemo02Category：先校验父级与名字唯一，再 insert。 */
  async createDemo02Category(ts: TenantScope, operator: bigint | null, req: Demo02CategorySaveReqVO): Promise<bigint> {
    await this.validateParentDemo02Category(ts, null, req.parentId);
    await this.validateDemo02CategoryNameUnique(ts, null, req.parentId, req.name);
    const values: Record<string, unknown> = { ...insertAudit(this.clock.format(new Date()), operator) };
    setIfNotNull(values, 'name', req.name);
    setIfNotNull(values, 'parent_id', req.parentId);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, ts, values));
  }

  /** updateDemo02Category：存在、父级、名字唯一，再 updateById（只写非 null 的字段）。 */
  async updateDemo02Category(ts: TenantScope, operator: bigint | null, req: Demo02CategorySaveReqVO): Promise<void> {
    const id = await this.validateDemo02CategoryExists(ts, req.id);
    await this.validateParentDemo02Category(ts, id, req.parentId);
    await this.validateDemo02CategoryNameUnique(ts, id, req.parentId, req.name);
    const values: Record<string, unknown> = { ...updateAudit(this.clock.format(new Date()), operator) };
    setIfNotNull(values, 'name', req.name);
    setIfNotNull(values, 'parent_id', req.parentId);
    await this.repository.updateById(this.manager, ts, id, values);
  }

  /** deleteDemo02Category：存在，且没有子分类。 */
  async deleteDemo02Category(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validateDemo02CategoryExists(ts, id);
    if ((await this.repository.selectCountByParentId(this.manager, ts, id)) > 0n) {
      throw exception(DemoErrorCodes.DEMO02_CATEGORY_EXITS_CHILDREN);
    }
    await this.repository.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** getDemo02Category。 */
  getDemo02Category(ts: TenantScope, id: bigint): Promise<Demo02Category | null> {
    return this.repository.selectById(this.manager, ts, this.clock, id);
  }

  /** getDemo02CategoryList：按 id 倒序。 */
  getDemo02CategoryList(ts: TenantScope, req: Demo02CategoryListQuery): Promise<Demo02Category[]> {
    return this.repository.selectList(this.manager, ts, this.clock, req);
  }

  /** validateDemo02CategoryExists：selectById(null) 查不到，同样报不存在。 */
  private async validateDemo02CategoryExists(ts: TenantScope, id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getDemo02Category(ts, id)) === null) {
      throw exception(DemoErrorCodes.DEMO02_CATEGORY_NOT_EXISTS);
    }
    return id;
  }

  /**
   * validateParentDemo02Category：根（或 null）直接通过；不能是自己；父级必须存在；修改时沿父链向上走，
   * 遇到自己说明父级是自己的子孙（环路）。
   */
  private async validateParentDemo02Category(ts: TenantScope, id: bigint | null, parentId: bigint | null): Promise<void> {
    if (parentId === null || parentId === DEMO02_PARENT_ID_ROOT) {
      return;
    }
    if (id !== null && id === parentId) {
      throw exception(DemoErrorCodes.DEMO02_CATEGORY_PARENT_ERROR);
    }
    let parent = await this.repository.selectById(this.manager, ts, this.clock, parentId);
    if (parent === null) {
      throw exception(DemoErrorCodes.DEMO02_CATEGORY_PARENT_NOT_EXITS);
    }
    if (id === null) {
      return;
    }
    for (let i = 0; i < MAX_DEPTH; i++) {
      const next: bigint = parent.parentId;
      if (next === id) {
        throw exception(DemoErrorCodes.DEMO02_CATEGORY_PARENT_IS_CHILD);
      }
      if (next === DEMO02_PARENT_ID_ROOT) {
        break;
      }
      parent = await this.repository.selectById(this.manager, ts, this.clock, next);
      if (parent === null) {
        break;
      }
    }
  }

  /** validateDemo02CategoryNameUnique：同一父级下名字不能重复（修改时排除自己）。 */
  private async validateDemo02CategoryNameUnique(ts: TenantScope, id: bigint | null, parentId: bigint | null, name: string | null): Promise<void> {
    if (parentId === null || name === null) {
      // 请求校验已保证非 null；Java 的 eq(null) 条件查不到行
      return;
    }
    const found = await this.repository.selectByParentIdAndName(this.manager, ts, this.clock, parentId, name);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(DemoErrorCodes.DEMO02_CATEGORY_NAME_DUPLICATE);
    }
  }
}
