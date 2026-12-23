/**
 * 岗位与用户岗位表访问（PostMapper、UserPostMapper）。system_post、system_user_post 继承 BaseDO（没有 @TenantIgnore），
 * 按租户隔离；不受部门数据权限约束。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  onlyRow,
  sqlValue,
  toBigInt,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { eqIfPresent, likeIfPresent, selectPage } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { applyTenant, type TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** PostDO。 */
export interface Post {
  id: bigint;
  name: string;
  code: string;
  sort: number;
  status: number;
  remark: string | null;
  createTime: Date;
}

const POST_COLUMNS = ['id', 'name', 'code', 'sort', 'status', 'remark', 'create_time'];

function toPost(row: Row, clock: ZoneClock): Post {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    code: String(row.code),
    sort: toInt(row.sort),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** PostPageReqVO。 */
export interface PostPageQuery {
  page: PageParam;
  code: string | null;
  name: string | null;
  status: number | null;
}

@Injectable()
export class PostRepository {
  private select(manager: EntityManager, ts: TenantScope): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(Tables.POST, 'p'), ts, 'p'), 'p');
  }

  private async list(query: SelectQueryBuilder<ObjectLiteral>, clock: ZoneClock): Promise<Post[]> {
    const rows = await query.select(selectColumns('p', POST_COLUMNS)).orderBy('p.id').getRawMany<Row>();
    return rows.map((row) => toPost(row, clock));
  }

  async selectById(manager: EntityManager, ts: TenantScope, clock: ZoneClock, id: bigint): Promise<Post | null> {
    return (await this.list(this.select(manager, ts).andWhere('p.id = :id', { id: sqlValue(id) }).limit(1), clock))[0] ?? null;
  }

  /** PostMapper#selectByName / selectByCode（selectOne）：多于一行时按系统异常。 */
  async selectOneBy(manager: EntityManager, ts: TenantScope, clock: ZoneClock, column: 'name' | 'code', value: string): Promise<Post | null> {
    const query = this.select(manager, ts).andWhere(`p.${column} = :value`, { value }).limit(2);
    return onlyRow(await this.list(query, clock), `岗位的 ${column}`);
  }

  selectByIds(manager: EntityManager, ts: TenantScope, clock: ZoneClock, ids: readonly bigint[]): Promise<Post[]> {
    if (ids.length === 0) {
      return Promise.resolve([]);
    }
    return this.list(this.select(manager, ts).andWhere('p.id IN (:...ids)', { ids: sqlValue(ids) }), clock);
  }

  selectEnabled(manager: EntityManager, ts: TenantScope, clock: ZoneClock): Promise<Post[]> {
    return this.list(this.select(manager, ts).andWhere('p.status = :status', { status: CommonStatus.ENABLE }), clock);
  }

  /** PostMapper#selectPage：code、name 模糊，status 相等，按 id 倒序。 */
  selectPage(manager: EntityManager, ts: TenantScope, clock: ZoneClock, req: PostPageQuery): Promise<PageResult<Post>> {
    return selectPage(
      () => eqIfPresent(likeIfPresent(likeIfPresent(this.select(manager, ts), 'p.code', req.code), 'p.name', req.name), 'p.status', req.status),
      selectColumns('p', POST_COLUMNS),
      [['p.id', 'DESC']],
      req.page,
      (row) => toPost(row, clock),
    );
  }

  insert(manager: EntityManager, ts: TenantScope, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.POST, { ...values, tenant_id: ts.insertId() });
  }

  updateById(manager: EntityManager, ts: TenantScope, id: bigint, values: Record<string, unknown>): Promise<number> {
    const query = notDeleted(applyTenant(manager.createQueryBuilder().update(Tables.POST), ts)).andWhere('id = :id', { id: sqlValue(id) });
    return executeUpdate(query, values);
  }

  /** deleteById / deleteByIds：逻辑删除并填充审计列（audit 为 updateAudit 的结果）。 */
  deleteByIds(manager: EntityManager, ts: TenantScope, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    const query = applyTenant(manager.createQueryBuilder().update(Tables.POST), ts).andWhere('id IN (:...ids)', { ids: sqlValue(ids) });
    return markDeleted(query, audit);
  }

  /** UserPostMapper#selectListByUserId 的岗位编号（按主键顺序）。 */
  async selectUserPostIds(manager: EntityManager, ts: TenantScope, userId: bigint): Promise<bigint[]> {
    const query = manager.createQueryBuilder().select('up.post_id', 'post_id').from(Tables.USER_POST, 'up');
    const rows = await notDeleted(applyTenant(query, ts, 'up'), 'up')
      .andWhere('up.user_id = :userId', { userId: sqlValue(userId) })
      .orderBy('up.id')
      .getRawMany<Row>();
    return rows.map((row) => toBigInt(row.post_id));
  }

  /** UserPostMapper#insertBatch。 */
  async insertUserPosts(manager: EntityManager, ts: TenantScope, userId: bigint, postIds: readonly bigint[], audit: Record<string, string | null>): Promise<void> {
    for (const postId of postIds) {
      await insertRow(manager, Tables.USER_POST, { user_id: userId, post_id: postId, ...audit, tenant_id: ts.insertId() });
    }
  }

  /** UserPostMapper#deleteByUserIdAndPostId；postIds 为 null 时按 deleteByUserId 删除全部。 */
  async deleteUserPosts(manager: EntityManager, ts: TenantScope, userId: bigint, postIds: readonly bigint[] | null): Promise<void> {
    if (postIds !== null && postIds.length === 0) {
      return;
    }
    const query = applyTenant(manager.createQueryBuilder().update(Tables.USER_POST), ts).andWhere('user_id = :userId', {
      userId: sqlValue(userId),
    });
    if (postIds !== null) {
      query.andWhere('post_id IN (:...postIds)', { postIds: sqlValue(postIds) });
    }
    await markDeleted(query);
  }
}
