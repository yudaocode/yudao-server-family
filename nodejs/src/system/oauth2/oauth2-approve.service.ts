/**
 * OAuth2 批准（OAuth2ApproveServiceImpl）：记录用户对客户端 scope 的授权，有效期 30 天。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { transaction } from '../../framework/db/database.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { OAuth2ApproveRepository, type OAuth2ApproveRow } from './oauth2-approve.repository.js';
import { OAuth2OpenClientService } from './oauth2-open-client.service.js';
import { containsAll } from './oauth2-utils.js';

/** 批准的过期时间，默认 30 天（Java TIMEOUT，单位秒）。 */
const TIMEOUT_SECONDS = 30 * 24 * 60 * 60;

/** `Map<String, Boolean>` 的值：请求里的 JSON 值，不是布尔时 Java 在取值处抛 ClassCastException 或 NullPointerException（系统异常）。 */
export function unboxApproved(value: unknown): boolean {
  if (typeof value !== 'boolean') {
    throw new SystemError(`scope 的值不是布尔：${JSON.stringify(value)}`);
  }
  return value;
}

@Injectable()
export class OAuth2ApproveService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(OAuth2ApproveRepository) private readonly repository: OAuth2ApproveRepository,
    @Inject(OAuth2OpenClientService) private readonly clients: OAuth2OpenClientService,
  ) {}

  /**
   * checkForPreApproval（@Transactional）：请求的 scope 都在客户端的自动授权里时，把它们逐个记为已批准并返回 true；
   * 否则看用户已批准且未过期的 scope 是否包含请求的全部。hutool containsAll 在请求的 scope 为空时恒为 true。
   */
  async checkForPreApproval(
    scope: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    requestedScopes: readonly string[],
  ): Promise<boolean> {
    return await transaction(this.dataSource, async (manager) => {
      const client = await this.clients.validOAuthClientFromCache(clientId);
      if (containsAll(client.autoApproveScopes, requestedScopes)) {
        // gh-877：全部自动授权时也要把批准记进批准表
        const expireTime = new Date(Date.now() + TIMEOUT_SECONDS * 1000);
        for (const item of requestedScopes) {
          await this.saveApprove(manager, scope, operator, userId, userType, clientId, item, true, expireTime);
        }
        return true;
      }
      const approves = await this.getApproveListIn(manager, scope, userId, userType, clientId);
      const approved = approves.filter((item) => item.approved).map((item) => item.scope);
      return containsAll(approved, requestedScopes);
    });
  }

  /**
   * updateAfterApproval（@Transactional）：请求的 scope 为空时通过；否则逐个保存批准结果，至少有一个同意才通过。
   * 值不是布尔时在该项处按系统异常，整个事务回滚。
   */
  async updateAfterApproval(
    scope: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    requestedScopes: ReadonlyArray<readonly [string, unknown]>,
  ): Promise<boolean> {
    if (requestedScopes.length === 0) {
      return true;
    }
    return await transaction(this.dataSource, async (manager) => {
      let success = false; // 需要至少有一个同意
      const expireTime = new Date(Date.now() + TIMEOUT_SECONDS * 1000);
      for (const [item, value] of requestedScopes) {
        const approved = unboxApproved(value);
        if (approved) {
          success = true;
        }
        await this.saveApprove(manager, scope, operator, userId, userType, clientId, item, approved, expireTime);
      }
      return success;
    });
  }

  /** getApproveList：用户对客户端已批准或拒绝、且未过期的 scope（过期时间早于现在的去掉）。 */
  getApproveList(scope: TenantScope, userId: bigint, userType: number, clientId: string): Promise<OAuth2ApproveRow[]> {
    return this.getApproveListIn(this.dataSource.manager, scope, userId, userType, clientId);
  }

  private async getApproveListIn(
    manager: EntityManager,
    scope: TenantScope,
    userId: bigint,
    userType: number,
    clientId: string,
  ): Promise<OAuth2ApproveRow[]> {
    const approves = await this.repository.selectList(manager, scope, userId, userType, clientId);
    return approves.filter((item) => Date.now() <= item.expiresTime.getTime());
  }

  /** saveApprove：先按（用户、用户类型、客户端、scope）更新，恰好更新一行即结束，否则插入。 */
  private async saveApprove(
    manager: EntityManager,
    tenant: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    scope: string,
    approved: boolean,
    expiresTime: Date,
  ): Promise<void> {
    const save = { userId, userType, clientId, scope, approved, expiresTime };
    if ((await this.repository.update(manager, tenant, save, operator)) === 1) {
      return;
    }
    await this.repository.insert(manager, tenant, save, operator);
  }
}
