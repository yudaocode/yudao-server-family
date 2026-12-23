/**
 * 访问令牌与刷新令牌（OAuth2TokenServiceImpl、OAuth2AccessTokenRedisDAO）。
 *
 * 令牌是 `crypto.randomUUID()` 去掉连字符的 32 位小写十六进制（Java IdUtil.fastSimpleUUID），不用 JWT。
 * 令牌校验以数据库为准（每次查库）；Redis 的 `oauth2_access_token:{token}` 只按 Java 格式写入和删除，供同库运行的
 * Java 实例读取，吊销提交后立即生效。
 *
 * 租户语义（与 Rust 评审收敛的结果一致，见 rust/AGENTS.md 第 9 节）：
 *   - 按令牌值识别（鉴权、刷新时查找刷新令牌）是全局查询，识别出的令牌归属由守卫与请求租户比对（不一致 403）；
 *   - 刷新、登出只在令牌所属租户与请求租户一致时进行：刷新报 400「无效的刷新令牌」，登出什么都不做；
 *   - 锁序统一为「用户行 → 刷新令牌行 → 访问令牌行」：签发先 FOR SHARE 锁用户行并复核启用，刷新再 FOR UPDATE
 *     锁刷新令牌行；登出先锁刷新令牌行，再加锁读取并删除该组访问令牌；
 *   - 提交后的 Redis 写入、删除是可恢复的副作用：失败只记日志，不把已提交的结果报成失败。
 */
import { randomUUID } from 'node:crypto';

import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { exception, exception0, SystemError } from '../../framework/common/exception/service-exception.js';
import { getLogger } from '../../framework/config/logger.js';
import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import { type LoginUser } from '../../framework/security/login-user.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { toWire } from '../../framework/web/wire.js';
import type { OAuth2AccessToken, OAuth2Client, OAuth2RefreshToken } from '../entity/tables.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { UserService } from '../user/user.service.js';
import { OAuth2ClientService } from './oauth2-client.service.js';
import { type AccessTokenPageQuery, type AccessTokenPageRow, GLOBAL_LOOKUP, OAuth2TokenRepository } from './oauth2-token.repository.js';

const logger = getLogger('oauth2-token');

const REDIS_KEY_PREFIX = 'oauth2_access_token:';

/** Java REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE。 */
const REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE = 500;

const invalidRefreshToken = () => exception0(400, '无效的刷新令牌');
const refreshClientMismatch = () => exception0(400, '刷新令牌的客户端编号不正确');
const refreshExpired = () => exception0(401, '刷新令牌已过期');
const accessNotFound = () => exception0(401, '访问令牌不存在');
const accessExpired = () => exception0(401, '访问令牌已过期');

/** IdUtil.fastSimpleUUID()：随机 UUID 去掉横线。 */
export function generateToken(): string {
  return randomUUID().replaceAll('-', '');
}

function isExpired(time: Date): boolean {
  return Date.now() > time.getTime();
}

/** 令牌所属租户与请求租户一致时，返回令牌所属租户的作用域。 */
function owned(request: TenantScope, tokenTenantId: bigint): TenantScope | null {
  return request.id !== null && request.id === tokenTenantId ? TenantScope.of(tokenTenantId) : null;
}

/** 登出时本次没有删除任何行，回滚空事务。 */
class NothingRemoved extends Error {}

@Injectable()
export class OAuth2TokenService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(REDIS_CLIENT) private readonly redis: RedisClient,
    @Inject(UserService) private readonly users: UserService,
    @Inject(OAuth2ClientService) private readonly clients: OAuth2ClientService,
    @Inject(OAuth2TokenRepository) private readonly repository: OAuth2TokenRepository,
  ) {}

  /** Java buildUserInfo：管理员为 {nickname, deptId}（deptId 为字符串或 null），其它用户类型为空对象。 */
  private async buildUserInfo(
    manager: EntityManager,
    tenantId: bigint,
    userId: bigint,
    userType: number,
  ): Promise<string> {
    if (userId <= 0n || userType !== UserType.ADMIN) {
      return '{}';
    }
    const user = await this.users.getUser(TenantScope.of(tenantId), userId, manager);
    if (user === null) {
      throw new SystemError('构建令牌用户信息时用户不存在');
    }
    return JSON.stringify({ nickname: user.nickname, deptId: user.deptId === null ? null : user.deptId.toString() });
  }

  /** 签发前在事务里锁住用户行并复核状态（只对管理员）；用户已删除或停用时返回 false。 */
  private async lockActiveUser(manager: EntityManager, scope: TenantScope, userId: bigint, userType: number): Promise<boolean> {
    // client_credentials 授权的用户编号为 0，没有用户行（Java buildUserInfo 对 userId <= 0 同样跳过）
    if (userType !== UserType.ADMIN || userId <= 0n) {
      return true;
    }
    const user = await this.users.lockForToken(manager, scope, userId);
    return user !== null && user.status === CommonStatus.ENABLE;
  }

  /**
   * Java createAccessToken：同一事务内先插入刷新令牌再插入访问令牌，提交后写 Redis。事务内锁住用户行复核状态，
   * 与并发的禁用、删除串行；此时用户已被禁用则返回「登录失败，账号被禁用」。scopes 按 JacksonTypeHandler 存成 JSON 数组，
   * 账号密码登录等不带授权范围时为 NULL。
   */
  async createAccessToken(
    scope: TenantScope,
    userId: bigint,
    userType: number,
    clientId: string,
    operator: bigint | null,
    scopes: ReadonlyArray<string | null> | null = null,
  ): Promise<OAuth2AccessToken> {
    const client = await this.clients.validOAuthClient(clientId);
    const tenantId = scope.insertId();
    const created = await transaction(this.dataSource, async (manager) => {
      if (!(await this.lockActiveUser(manager, scope, userId, userType))) {
        throw exception(ErrorCodes.AUTH_LOGIN_USER_DISABLED);
      }
      const refresh: Omit<OAuth2RefreshToken, 'id'> = {
        userId,
        refreshToken: generateToken(),
        userType,
        clientId: client.clientId,
        scopes: scopes === null ? null : JSON.stringify(scopes),
        expiresTime: new Date(Date.now() + client.refreshTokenValiditySeconds * 1000),
        tenantId,
      };
      const id = await this.repository.insertRefreshToken(manager, refresh, operator);
      return this.insertAccessToken(manager, { ...refresh, id }, client, operator);
    });
    await this.cacheAccessToken(created);
    return created;
  }

  private async insertAccessToken(
    manager: EntityManager,
    refresh: OAuth2RefreshToken,
    client: OAuth2Client,
    operator: bigint | null,
  ): Promise<OAuth2AccessToken> {
    const token: Omit<OAuth2AccessToken, 'id'> = {
      userId: refresh.userId,
      userType: refresh.userType,
      userInfo: await this.buildUserInfo(manager, refresh.tenantId, refresh.userId, refresh.userType),
      accessToken: generateToken(),
      refreshToken: refresh.refreshToken,
      clientId: client.clientId,
      scopes: refresh.scopes,
      expiresTime: new Date(Date.now() + client.accessTokenValiditySeconds * 1000),
      tenantId: refresh.tenantId,
    };
    const id = await this.repository.insertAccessToken(manager, token, operator);
    return { ...token, id };
  }

  /**
   * Java refreshAccessToken：不轮换刷新令牌、不删旧访问令牌；过期时删除该组令牌并返回 401。
   * 只在刷新令牌属于请求租户时处理（Java 跨租户时在构建用户信息处 NPE 返回系统异常；家族统一返回「无效的刷新令牌」）。
   * 签发在事务里锁住用户行与刷新令牌行：刷新令牌已被吊销、用户已停用或删除时同样返回「无效的刷新令牌」。
   */
  async refreshAccessToken(
    scope: TenantScope,
    refreshToken: string,
    clientId: string,
    operator: bigint | null,
  ): Promise<OAuth2AccessToken> {
    const found = await this.repository.selectRefreshToken(this.dataSource.manager, GLOBAL_LOOKUP, refreshToken, false);
    if (found === null) {
      throw invalidRefreshToken();
    }
    const ownedScope = owned(scope, found.tenantId);
    if (ownedScope === null) {
      logger.warn({ tokenTenant: String(found.tenantId), requestTenant: scope.toString() }, '刷新令牌不属于请求租户');
      throw invalidRefreshToken();
    }
    const client = await this.clients.validOAuthClient(clientId);
    if (clientId !== found.clientId) {
      throw refreshClientMismatch();
    }
    const outcome = await transaction(
      this.dataSource,
      async (manager): Promise<{ created: OAuth2AccessToken } | { expired: string[] }> => {
        // 锁顺序与吊销一致：先用户行，再刷新令牌；过期与用户状态都按锁住后的当前行判断
        const active = await this.lockActiveUser(manager, ownedScope, found.userId, found.userType);
        const locked = await this.repository.selectRefreshToken(manager, ownedScope, refreshToken, true);
        if (locked === null) {
          throw invalidRefreshToken();
        }
        if (isExpired(locked.expiresTime)) {
          // Java 先判过期：删除该组令牌并提交，再返回 401（与用户是否停用无关）。访问令牌与刷新令牌都按主键删除
          // （deleteById，填充审计列，updater 为请求的登录用户）
          const removed = await this.removeAccessTokensByRefreshToken(manager, ownedScope, refreshToken, null, operator);
          if (await this.repository.deleteRefreshTokenById(manager, ownedScope, locked.id, operator)) {
            removed.push(refreshToken);
          }
          return { expired: removed };
        }
        if (!active) {
          throw invalidRefreshToken();
        }
        return { created: await this.insertAccessToken(manager, locked, client, operator) };
      },
    );
    if ('expired' in outcome) {
      await this.uncache(outcome.expired);
      throw refreshExpired();
    }
    await this.cacheAccessToken(outcome.created);
    return outcome.created;
  }

  /**
   * Java checkAccessToken：全局识别；访问令牌查不到时再按刷新令牌查（Java getAccessToken，WebSocket 等只能带一个
   * 令牌的场景）。令牌不存在或过期时抛 401 业务异常。
   */
  async checkAccessToken(token: string): Promise<LoginUser> {
    const manager = this.dataSource.manager;
    let found = await this.repository.selectAccessToken(manager, GLOBAL_LOOKUP, token);
    if (found === null) {
      const refresh = await this.repository.selectRefreshToken(manager, GLOBAL_LOOKUP, token, false);
      if (refresh !== null && !isExpired(refresh.expiresTime)) {
        found = {
          id: refresh.id,
          userId: refresh.userId,
          userType: refresh.userType,
          userInfo: await this.buildUserInfo(manager, refresh.tenantId, refresh.userId, refresh.userType),
          accessToken: refresh.refreshToken,
          refreshToken: refresh.refreshToken,
          clientId: refresh.clientId,
          scopes: refresh.scopes,
          expiresTime: refresh.expiresTime,
          tenantId: refresh.tenantId,
        };
      }
    }
    if (found === null) {
      throw accessNotFound();
    }
    if (isExpired(found.expiresTime)) {
      throw accessExpired();
    }
    return loginUserOf(found);
  }

  /**
   * 删除同一刷新令牌下的访问令牌（租户内，按主键 deleteById，updater 为 operator），返回实际被本次删除的访问令牌值。
   * 锁序：先锁刷新令牌行，等并发的刷新签发提交并挡住之后的签发；再加锁读取该组访问令牌。
   */
  private async removeAccessTokensByRefreshToken(
    manager: EntityManager,
    scope: TenantScope,
    refreshToken: string,
    current: OAuth2AccessToken | null,
    operator: bigint | null,
  ): Promise<string[]> {
    await this.repository.selectRefreshToken(manager, scope, refreshToken, true);
    const tokens = await this.repository.selectAccessTokensByRefreshTokenForUpdate(manager, scope, refreshToken);
    if (current !== null && !tokens.some((item) => item.id === current.id)) {
      tokens.push(current);
    }
    const removed: string[] = [];
    for (const item of tokens) {
      if (await this.repository.deleteAccessTokenById(manager, scope, item.id, operator)) {
        removed.push(item.accessToken);
      }
    }
    return removed;
  }

  /** OAuth2TokenServiceImpl#getAccessTokenPage：请求租户内未过期的访问令牌。 */
  getAccessTokenPage(scope: TenantScope, req: AccessTokenPageQuery): Promise<PageResult<AccessTokenPageRow>> {
    return this.repository.selectAccessTokenPage(this.dataSource.manager, scope, req);
  }

  /**
   * Java removeAccessToken：删除同一刷新令牌下的全部访问令牌和刷新令牌。只处理属于请求租户的令牌；令牌不存在、
   * 不属于请求租户或已被并发删除时返回 null，调用方不记登出日志、不清缓存。
   * 访问令牌按主键删除（填充审计列，updater 为请求的登录用户 operator）；刷新令牌按令牌值删除（delete(Wrapper)，不填充）。
   */
  async removeAccessToken(scope: TenantScope, accessToken: string, operator: bigint | null): Promise<OAuth2AccessToken | null> {
    const found = await this.repository.selectAccessToken(this.dataSource.manager, GLOBAL_LOOKUP, accessToken);
    if (found === null) {
      return null;
    }
    const ownedScope = owned(scope, found.tenantId);
    if (ownedScope === null) {
      logger.warn({ tokenTenant: String(found.tenantId), requestTenant: scope.toString() }, '退出的令牌不属于请求租户，忽略');
      return null;
    }
    let removed: string[];
    try {
      removed = await transaction(this.dataSource, async (manager) => {
        const tokens = await this.removeAccessTokensByRefreshToken(manager, ownedScope, found.refreshToken, found, operator);
        const refreshDeleted = await this.repository.deleteRefreshToken(manager, ownedScope, found.refreshToken);
        if (tokens.length === 0 && !refreshDeleted) {
          throw new NothingRemoved();
        }
        return [...tokens, found.refreshToken];
      });
    } catch (error) {
      if (error instanceof NothingRemoved) {
        return null;
      }
      throw error;
    }
    await this.uncache(removed);
    return found;
  }

  /**
   * OAuth2TokenServiceImpl#removeAdminUserTokens：在调用方事务里按租户删除这些管理员的授权码、访问令牌（按主键升序逐个删）
   * 与刷新令牌，返回提交后要清理缓存的令牌值（访问令牌、它的刷新令牌、刷新令牌），每批 500 个用户。
   *
   * 调用方在 READ COMMITTED 事务里先锁了用户行，并发签发会在锁用户行时等待并看到新状态。锁序统一为用户行 → 刷新令牌行
   * → 访问令牌行（Java 先删访问令牌再删刷新令牌；这里为与登出锁序一致先按主键锁刷新令牌，删除结果不变）。
   * 三类凭证都按主键删除（deleteById/deleteByIds），填充审计列，updater 为执行禁用、删除的管理员 operator。
   */
  async removeAdminUserTokens(
    manager: EntityManager,
    scope: TenantScope,
    userIds: readonly bigint[],
    operator: bigint | null,
  ): Promise<string[]> {
    const ids = [...new Set(userIds)];
    const tokens = new Set<string>();
    for (let start = 0; start < ids.length; start += REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE) {
      const batch = ids.slice(start, start + REMOVE_ADMIN_USER_TOKENS_BATCH_SIZE);
      await this.repository.deleteCodesByAdmins(manager, scope, batch, operator);
      let refreshTokens = await this.repository.selectRefreshTokensByAdmins(manager, scope, batch);
      if (refreshTokens.length > 0) {
        refreshTokens = await this.repository.selectRefreshTokensByIdsForUpdate(
          manager,
          scope,
          refreshTokens.map((item) => item.id),
        );
      }
      const accessTokens = await this.repository.selectAccessTokensByAdmins(manager, scope, batch);
      for (const item of accessTokens) {
        await this.repository.deleteAccessTokenById(manager, scope, item.id, operator);
      }
      if (refreshTokens.length > 0) {
        await this.repository.deleteRefreshTokensByIds(
          manager,
          scope,
          refreshTokens.map((item) => item.id),
          operator,
        );
      }
      accessTokens.forEach((item) => tokens.add(item.accessToken));
      accessTokens.forEach((item) => tokens.add(item.refreshToken));
      refreshTokens.forEach((item) => tokens.add(item.refreshToken));
    }
    return [...tokens];
  }

  /** 账号变更提交后清理令牌缓存：失败重试一次，仍失败只记日志（变更已提交）。 */
  async uncacheAfterCommit(tokens: readonly string[]): Promise<void> {
    if (tokens.length === 0) {
      return;
    }
    const keys = tokens.map((token) => REDIS_KEY_PREFIX + token);
    try {
      await this.redis.del(keys);
    } catch (error) {
      logger.warn({ count: keys.length, err: error }, '清理账号的令牌缓存失败，重试一次');
      try {
        await this.redis.del(keys);
      } catch (retryError) {
        logger.error({ count: keys.length, err: retryError }, '账号变更已提交，清理令牌缓存失败');
      }
    }
  }

  /**
   * 提交后写 Redis 缓存（Java OAuth2AccessTokenRedisDAO#set，值为 OAuth2AccessTokenDO 的 JSON，审计字段置空）。
   * 失败只记日志；写入后按令牌所属租户复核令牌行仍在，已被并发撤销或复核失败时删掉刚写的缓存（鉴权仍以数据库为准）。
   */
  private async cacheAccessToken(token: OAuth2AccessToken): Promise<void> {
    const ttlSeconds = Math.floor((token.expiresTime.getTime() - Date.now()) / 1000);
    if (ttlSeconds <= 0) {
      return;
    }
    try {
      const value = JSON.stringify(
        toWire({
          id: token.id,
          accessToken: token.accessToken,
          refreshToken: token.refreshToken,
          userId: token.userId,
          userType: token.userType,
          userInfo: parseJsonOrNull(token.userInfo),
          clientId: token.clientId,
          scopes: token.scopes === null ? null : parseJsonOrNull(token.scopes),
          expiresTime: token.expiresTime,
          tenantId: token.tenantId,
          createTime: null,
          updateTime: null,
          creator: null,
          updater: null,
          deleted: null,
        }),
      );
      await this.redis.set(REDIS_KEY_PREFIX + token.accessToken, value, {
        expiration: { type: 'EX', value: ttlSeconds },
      });
    } catch (error) {
      logger.warn({ userId: String(token.userId), err: error }, '写入访问令牌缓存失败，令牌已生效');
      return;
    }
    let alive = false;
    try {
      alive = await this.repository.existsAccessToken(this.dataSource.manager, TenantScope.of(token.tenantId), token.id);
    } catch (error) {
      logger.warn({ userId: String(token.userId), err: error }, '复核访问令牌失败，删除刚写入的缓存');
    }
    if (!alive) {
      await this.uncache([token.accessToken]);
    }
  }

  /** 提交后删除 Redis 缓存，失败只记日志。 */
  private async uncache(tokens: readonly string[]): Promise<void> {
    if (tokens.length === 0) {
      return;
    }
    try {
      await this.redis.del(tokens.map((token) => REDIS_KEY_PREFIX + token));
    } catch (error) {
      logger.error({ count: tokens.length, err: error }, '清理访问令牌缓存失败');
    }
  }
}

function parseJsonOrNull(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

/** 令牌行转成登录用户：userInfo 里的字符串字段、scopes 列表。 */
function loginUserOf(token: OAuth2AccessToken): LoginUser {
  const info: Record<string, string> = {};
  const parsed = parseJsonOrNull(token.userInfo);
  if (parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)) {
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof value === 'string') {
        info[key] = value;
      }
    }
  }
  const scopes = token.scopes === null ? null : parseJsonOrNull(token.scopes);
  return {
    id: token.userId,
    userType: token.userType,
    tenantId: token.tenantId,
    scopes: Array.isArray(scopes) ? scopes.filter((item): item is string => typeof item === 'string') : [],
    expiresTime: token.expiresTime,
    info,
    visitTenantId: null,
  };
}
