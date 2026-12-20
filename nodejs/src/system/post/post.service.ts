/**
 * 岗位（PostServiceImpl）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import type { PostSaveReqVO } from './post.dto.js';
import { type Post, type PostPageQuery, PostRepository } from './post.repository.js';

@Injectable()
export class PostService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(PostRepository) private readonly repository: PostRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** PostServiceImpl#createPost；status 为 null 时 Java 插入违反 NOT NULL，按系统异常。 */
  async createPost(ts: TenantScope, operator: bigint | null, req: PostSaveReqVO): Promise<bigint> {
    await this.validatePostForCreateOrUpdate(ts, null, req.name ?? '', req.code ?? '');
    if (req.status === null) {
      throw new SystemError('system_post.status 不能为 null');
    }
    const values: Record<string, unknown> = {
      name: req.name,
      code: req.code,
      sort: req.sort,
      status: req.status,
      ...insertAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insert(this.manager, ts, values));
  }

  /** PostServiceImpl#updatePost：只写非 null 的字段。 */
  async updatePost(ts: TenantScope, operator: bigint | null, req: PostSaveReqVO): Promise<void> {
    await this.validatePostForCreateOrUpdate(ts, req.id, req.name ?? '', req.code ?? '');
    if (req.id === null) {
      return;
    }
    const values: Record<string, unknown> = {
      name: req.name,
      code: req.code,
      sort: req.sort,
      ...updateAudit(this.clock.format(new Date()), operator),
    };
    setIfNotNull(values, 'status', req.status);
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateById(this.manager, ts, req.id, values);
  }

  /** PostServiceImpl#deletePost。 */
  async deletePost(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validatePostExists(ts, id);
    await this.repository.deleteByIds(this.manager, ts, [id], updateAudit(this.clock.format(new Date()), operator));
  }

  /** PostServiceImpl#deletePostList：不校验是否存在；null 成员匹配不到行。 */
  async deletePostList(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteByIds(this.manager, ts, ids, updateAudit(this.clock.format(new Date()), operator));
  }

  private async validatePostForCreateOrUpdate(ts: TenantScope, id: bigint | null, name: string, code: string): Promise<void> {
    await this.validatePostExists(ts, id);
    const byName = await this.repository.selectFirstBy(this.manager, ts, this.clock, 'name', name);
    if (byName !== null && (id === null || byName.id !== id)) {
      throw exception(ErrorCodes.POST_NAME_DUPLICATE);
    }
    const byCode = await this.repository.selectFirstBy(this.manager, ts, this.clock, 'code', code);
    if (byCode !== null && (id === null || byCode.id !== id)) {
      throw exception(ErrorCodes.POST_CODE_DUPLICATE);
    }
  }

  private async validatePostExists(ts: TenantScope, id: bigint | null): Promise<void> {
    if (id === null) {
      return;
    }
    if ((await this.getPost(ts, id)) === null) {
      throw exception(ErrorCodes.POST_NOT_FOUND);
    }
  }

  /** PostServiceImpl#getPost。 */
  getPost(ts: TenantScope, id: bigint, manager?: EntityManager): Promise<Post | null> {
    return this.repository.selectById(manager ?? this.manager, ts, this.clock, id);
  }

  /** PostServiceImpl#getPostList(ids)：按主键升序。 */
  getPostList(ts: TenantScope, ids: readonly bigint[], manager?: EntityManager): Promise<Post[]> {
    return this.repository.selectByIds(manager ?? this.manager, ts, this.clock, ids);
  }

  /** 开启的岗位，按 sort 稳定排序（PostController#getSimplePostList）。 */
  async getSimplePostList(ts: TenantScope): Promise<Post[]> {
    const rows = await this.repository.selectEnabled(this.manager, ts, this.clock);
    return rows.sort((a, b) => a.sort - b.sort);
  }

  /** PostServiceImpl#getPostPage。 */
  getPostPage(ts: TenantScope, req: PostPageQuery): Promise<PageResult<Post>> {
    return this.repository.selectPage(this.manager, ts, this.clock, req);
  }

  /** PostServiceImpl#validatePostList：每个岗位存在且开启。 */
  async validatePostList(ts: TenantScope, ids: readonly bigint[], manager?: EntityManager): Promise<void> {
    if (ids.length === 0) {
      return;
    }
    const posts = new Map((await this.getPostList(ts, ids, manager)).map((post) => [post.id, post]));
    for (const id of ids) {
      const found = posts.get(id);
      if (found === undefined) {
        throw exception(ErrorCodes.POST_NOT_FOUND);
      }
      if (found.status !== CommonStatus.ENABLE) {
        throw exception(ErrorCodes.POST_NOT_ENABLE, found.name);
      }
    }
  }

  /** UserPostMapper#selectListByUserId 的岗位编号。 */
  getUserPostIds(ts: TenantScope, userId: bigint, manager?: EntityManager): Promise<bigint[]> {
    return this.repository.selectUserPostIds(manager ?? this.manager, ts, userId);
  }

  /** UserPostMapper#insertBatch。 */
  insertUserPosts(manager: EntityManager, ts: TenantScope, operator: bigint | null, userId: bigint, postIds: readonly bigint[]): Promise<void> {
    return this.repository.insertUserPosts(manager, ts, userId, postIds, insertAudit(this.clock.format(new Date()), operator));
  }

  /** UserPostMapper#deleteByUserIdAndPostId / deleteByUserId（postIds 为 null）。 */
  deleteUserPosts(manager: EntityManager, ts: TenantScope, userId: bigint, postIds: readonly bigint[] | null): Promise<void> {
    return this.repository.deleteUserPosts(manager, ts, userId, postIds);
  }
}
