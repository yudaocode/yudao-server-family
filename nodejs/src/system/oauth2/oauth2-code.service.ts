/**
 * OAuth2 授权码（OAuth2CodeServiceImpl）：创建有效期 5 分钟的授权码，换取访问令牌时消费（逻辑删除）。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { transaction } from '../../framework/db/database.js';
import { exception } from '../../framework/common/exception/service-exception.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { encodeList } from './oauth2-client.service.js';
import { OAuth2OpenErrorCodes } from './oauth2-error-code.js';
import { type OAuth2CodeRow, OAuth2CodeRepository } from './oauth2-code.repository.js';
import { generateToken } from './oauth2-token.service.js';

/** 授权码的过期时间，默认 5 分钟（Java TIMEOUT，单位秒）。 */
const TIMEOUT_SECONDS = 5 * 60;

@Injectable()
export class OAuth2CodeService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(OAuth2CodeRepository) private readonly repository: OAuth2CodeRepository,
  ) {}

  /**
   * createAuthorizationCode：授权码是 `IdUtil.fastSimpleUUID()`，scopes 按 JacksonTypeHandler 写成 JSON 数组，
   * operator 为登录用户（creator、updater）。
   */
  async createAuthorizationCode(
    scope: TenantScope,
    operator: bigint | null,
    userId: bigint,
    userType: number,
    clientId: string,
    scopes: readonly string[],
    redirectUri: string | null,
    state: string | null,
  ): Promise<string> {
    const code = generateToken();
    await this.repository.insert(
      this.dataSource.manager,
      scope,
      {
        code,
        userId,
        userType,
        clientId,
        scopes: encodeList(scopes),
        redirectUri,
        state,
        expiresTime: new Date(Date.now() + TIMEOUT_SECONDS * 1000),
      },
      operator,
    );
    return code;
  }

  /**
   * consumeAuthorizationCode：不存在（含 code 为 null）报「code 不存在」，已过期报「code 已过期」（过期的授权码不删除），
   * 否则逻辑删除并返回。与 Java 不同：查询与删除在一个事务里并加锁，同一授权码并发兑换时只有一个请求成功。
   */
  async consumeAuthorizationCode(scope: TenantScope, operator: bigint | null, code: string | null): Promise<OAuth2CodeRow> {
    if (code === null) {
      // Java 的 selectOne(code = null) 查不到任何行
      throw exception(OAuth2OpenErrorCodes.OAUTH2_CODE_NOT_EXISTS);
    }
    return await transaction(this.dataSource, async (manager) => {
      const found = await this.repository.selectByCode(manager, scope, code, true);
      if (found === null) {
        throw exception(OAuth2OpenErrorCodes.OAUTH2_CODE_NOT_EXISTS);
      }
      if (Date.now() > found.expiresTime.getTime()) {
        throw exception(OAuth2OpenErrorCodes.OAUTH2_CODE_EXPIRE);
      }
      await this.repository.deleteById(manager, scope, found.id, operator);
      return found;
    });
  }
}
