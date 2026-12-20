/**
 * 社交客户端与社交用户（SocialClientServiceImpl 的授权与客户端管理、SocialUserServiceImpl），按 Go
 * `internal/system/social/service.go` 移植。平台请求在 provider/（JustAuth 1.16.7 的移植）。
 *
 * 三张表都继承 BaseDO 而未标 @TenantIgnore，按租户隔离。与 Java 的差异见 nodejs/AGENTS.md「社交登录」：
 *   - 凭据只取启用的社交客户端，不合并 yaml 的全局配置；
 *   - 每次登录、绑定都校验并一次性消费 state、向平台换码，不按 type + code + state 复用历史社交用户；未绑定的社交登录
 *     留一条 10 分钟的接续记录，供随后的账号密码登录绑定；
 *   - 不保存、不返回可复用的授权材料（令牌、授权码、state）；
 *   - 绑定先在事务外向平台换码，再在一个事务里锁定被绑定的用户、保存社交用户、替换绑定。
 */
import { createHash, randomUUID } from 'node:crypto';

import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import { transaction } from '../../framework/db/database.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { getLogger } from '../../framework/config/logger.js';
import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { UserRepository } from '../user/user.repository.js';
import { type SocialClient, type SocialRequest } from './provider/client.js';
import { isRawNumber, parseJson, rawTokenJson, rawUserInfoJson } from './provider/json.js';
import { AuthError, AuthorizeUnsupportedError, type AuthUser, goTrimSpace, sourceOf } from './provider/types.js';
import type { SocialClientSaveReqVO } from './social.dto.js';
import {
  type SocialClientPageQuery,
  type SocialClientRow,
  SocialRepository,
  type SocialUserPageQuery,
  type SocialUserRow,
} from './social.repository.js';

const logger = getLogger('social');

/** 测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE 的注入标识（空串表示请求真实平台）。 */
export const SOCIAL_API_BASE_OVERRIDE = Symbol('SOCIAL_API_BASE_OVERRIDE');

/** 社交平台客户端的注入标识。 */
export const SOCIAL_PLATFORM = Symbol('SOCIAL_PLATFORM');

/** 社交用户各列的最大字符数（system_social_user）。 */
const NICKNAME_MAX_CHARS = 32;
const AVATAR_MAX_CHARS = 255;

/** 未绑定的社交登录留给「账号密码登录并绑定」的接续记录。 */
const CONTINUATION_TTL_SECONDS = 10 * 60;
export const CONTINUATION_KEY_PREFIX = 'social_auth_continuation:';

/** 绑定的用途：账号密码登录时可以取用社交登录留下的接续记录；个人中心绑定只向平台换码。 */
export const BindPurpose = {
  FOR_LOGIN: 1,
  FOR_PROFILE: 2,
} as const;
export type BindPurpose = (typeof BindPurpose)[keyof typeof BindPurpose];

/** 请求已通过 @NotNull 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`社交客户端的 ${field} 为 null`);
  }
  return value;
}

function authFailure(reason: string): Error {
  return exception(ErrorCodes.SOCIAL_USER_AUTH_FAILURE, reason);
}

/** 按字符（码点）截断。 */
export function clip(value: string, maxChars: number): string {
  const chars = [...value];
  return chars.length <= maxChars ? value : chars.slice(0, maxChars).join('');
}

/**
 * 社交客户端的凭据指纹：数据行编号与应用编号、密钥、agentId、公钥按长度前缀（8 字节大端）拼接后的 SHA-256。同一数据行
 * 原地换了凭据时随之改变，只改名称等其它列时不变；只存摘要，不存凭据本身。
 */
export function clientFingerprint(row: Pick<SocialClientRow, 'id' | 'clientId' | 'clientSecret' | 'agentId' | 'publicKey'>): string {
  const hash = createHash('sha256');
  for (const part of [row.id.toString(), row.clientId, row.clientSecret, row.agentId ?? '', row.publicKey ?? '']) {
    const bytes = Buffer.from(part, 'utf8');
    const length = Buffer.alloc(8);
    length.writeBigUInt64BE(BigInt(bytes.length));
    hash.update(length);
    hash.update(bytes);
  }
  return hash.digest('hex');
}

/** 授权 state 绑定的上下文：租户、用户类型、平台与社交客户端。 */
export function stateBinding(ts: TenantScope, userType: number, socialType: number, clientId: bigint): string {
  return `${ts.id ?? 0n}:${userType}:${socialType}:${clientId}`;
}

/** 接续记录的键：按租户、用户类型、平台与授权码、state 的摘要区分（授权码与 state 不以明文出现在键里）。 */
export function continuationKey(tenantId: bigint, userType: number, socialType: number, code: string, state: string): string {
  const digest = createHash('sha256').update(`${code}\n${state}`, 'utf8').digest('hex');
  return `${CONTINUATION_KEY_PREFIX}${tenantId}:${userType}:${socialType}:${digest}`;
}

/** 接续记录的值（同 Go json.Marshal）：换码得到的社交用户与当时社交客户端的凭据指纹。 */
function encodeContinuation(socialUserId: bigint, fingerprint: string): string {
  return `{"socialUserId":${socialUserId},"clientFingerprint":${JSON.stringify(fingerprint)}}`;
}

function decodeContinuation(text: string): { socialUserId: bigint; clientFingerprint: string } {
  const value = parseJson(text) as Record<string, unknown> | null;
  const id = value?.socialUserId;
  const fingerprint = value?.clientFingerprint;
  if (!isRawNumber(id) || !/^-?\d+$/.test(id.rawJSON) || typeof fingerprint !== 'string') {
    throw new SystemError('社交登录接续记录格式不正确');
  }
  return { socialUserId: BigInt(id.rawJSON), clientFingerprint: fingerprint };
}

/** 启用的社交客户端构造出的授权请求，带客户端编号与凭据指纹（接续记录按指纹核对）。 */
interface BuiltRequest {
  request: SocialRequest;
  clientId: bigint;
  fingerprint: string;
}

@Injectable()
export class SocialService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(SocialRepository) private readonly repository: SocialRepository,
    @Inject(UserRepository) private readonly users: UserRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(REDIS_CLIENT) private readonly redis: RedisClient,
    @Inject(SOCIAL_PLATFORM) private readonly platform: SocialClient,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  // ========== 社交客户端 ==========

  /** SocialClientServiceImpl#createSocialClient：校验同一用户类型、平台只有一个，再按请求照写（含 id）。 */
  async createSocialClient(ts: TenantScope, operator: bigint | null, req: SocialClientSaveReqVO): Promise<bigint> {
    await this.validateClientUnique(ts, null, present(req.userType, 'userType'), present(req.socialType, 'socialType'));
    const values: Record<string, unknown> = {
      name: req.name,
      social_type: req.socialType,
      user_type: req.userType,
      client_id: req.clientId,
      client_secret: req.clientSecret,
      agent_id: req.agentId,
      public_key: req.publicKey,
      status: req.status,
      ...insertAudit(this.now(), operator),
    };
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertClient(this.manager, ts, values));
  }

  /** SocialClientServiceImpl#updateSocialClient：先校验存在（id 为 null 时查不到）与唯一，再只写非 null 的字段。 */
  async updateSocialClient(ts: TenantScope, operator: bigint | null, req: SocialClientSaveReqVO): Promise<void> {
    if (req.id === null) {
      throw exception(ErrorCodes.SOCIAL_CLIENT_NOT_EXISTS);
    }
    await this.validateClientExists(ts, req.id);
    await this.validateClientUnique(ts, req.id, present(req.userType, 'userType'), present(req.socialType, 'socialType'));
    const values: Record<string, unknown> = {
      name: req.name,
      social_type: req.socialType,
      user_type: req.userType,
      client_id: req.clientId,
      client_secret: req.clientSecret,
      status: req.status,
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'agent_id', req.agentId);
    setIfNotNull(values, 'public_key', req.publicKey);
    await this.repository.updateClientById(this.manager, ts, req.id, values);
  }

  /** SocialClientServiceImpl#deleteSocialClient：先校验存在，deleteById 逻辑删除同时写 updater 与 update_time。 */
  async deleteSocialClient(ts: TenantScope, operator: bigint | null, id: bigint): Promise<void> {
    await this.validateClientExists(ts, id);
    await this.repository.deleteClientByIds(this.manager, ts, [id], updateAudit(this.now(), operator));
  }

  /** SocialClientServiceImpl#deleteSocialClientList：deleteByIds，不校验存在。 */
  async deleteSocialClientList(ts: TenantScope, operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteClientByIds(this.manager, ts, ids, updateAudit(this.now(), operator));
  }

  getSocialClient(ts: TenantScope, id: bigint): Promise<SocialClientRow | null> {
    return this.repository.selectClientById(this.manager, ts, this.clock, id);
  }

  getSocialClientPage(ts: TenantScope, req: SocialClientPageQuery): Promise<PageResult<SocialClientRow>> {
    return this.repository.selectClientPage(this.manager, ts, this.clock, req);
  }

  private async validateClientExists(ts: TenantScope, id: bigint): Promise<void> {
    if ((await this.getSocialClient(ts, id)) === null) {
      throw exception(ErrorCodes.SOCIAL_CLIENT_NOT_EXISTS);
    }
  }

  /**
   * SocialClientServiceImpl#validateSocialClientUnique：同租户、同用户类型、同平台已有另一条即报错。库里已有多条时取第一行
   * （Java selectOne 报系统异常，nodejs/AGENTS.md 第 13 节「管理侧唯一性校验」）。
   */
  private async validateClientUnique(ts: TenantScope, id: bigint | null, userType: number, socialType: number): Promise<void> {
    const found = await this.repository.selectFirstClient(this.manager, ts, this.clock, userType, socialType);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.SOCIAL_CLIENT_UNIQUE);
    }
  }

  // ========== 授权 ==========

  /**
   * Java buildAuthRequest：平台 → 本租户该用户类型的社交客户端（selectOne，须启用）→ 构造请求。凭据不完整、回调地址
   * 不合法等按授权失败返回。
   */
  private async buildAuthRequest(ts: TenantScope, socialType: number, userType: number, redirectUri: string | null): Promise<BuiltRequest> {
    if (sourceOf(socialType) === null) {
      throw authFailure('社交平台未开启');
    }
    const found = await this.repository.selectOneClient(this.manager, ts, this.clock, userType, socialType);
    if (found === null || found.status !== CommonStatus.ENABLE) {
      throw authFailure('社交平台未配置');
    }
    let request: SocialRequest;
    try {
      request = this.platform.newRequest(
        socialType,
        { clientId: found.clientId, clientSecret: found.clientSecret, agentId: found.agentId ?? '', publicKey: found.publicKey ?? '' },
        redirectUri,
      );
    } catch (error) {
      if (error instanceof AuthError) {
        throw authFailure(error.message);
      }
      throw error;
    }
    return { request, clientId: found.id, fingerprint: clientFingerprint(found) };
  }

  /** Java getAuthorizeUrl：state 为去掉连字符的 UUID，写入 Redis 24 小时。小程序没有授权地址，按系统异常。 */
  async getAuthorizeUrl(ts: TenantScope, socialType: number, userType: number, redirectUri: string): Promise<string> {
    const built = await this.buildAuthRequest(ts, socialType, userType, redirectUri);
    const state = randomUUID().replaceAll('-', '');
    try {
      return await built.request.authorizeUrl(state, stateBinding(ts, userType, socialType, built.clientId));
    } catch (error) {
      if (error instanceof AuthorizeUnsupportedError) {
        throw new SystemError(`${built.request.source} 不支持获取授权 url，请使用小程序内置函数 wx.login() 登录获取 code`);
      }
      if (error instanceof AuthError) {
        throw authFailure(error.message);
      }
      throw error;
    }
  }

  /** Java getAuthUser：失败报授权失败（JustAuth 文案）；没有用户标识报「未获取到用户标识」。运行日志不记 state 与授权码。 */
  private async getAuthUser(
    ts: TenantScope,
    userType: number,
    socialType: number,
    built: BuiltRequest,
    code: string,
    state: string,
  ): Promise<AuthUser> {
    let user: AuthUser;
    try {
      user = await built.request.login(code, state, stateBinding(ts, userType, socialType, built.clientId));
    } catch (error) {
      if (error instanceof AuthError) {
        logger.info({ socialType, code: error.code, msg: error.message }, '[getAuthUser][请求社交平台]');
        throw authFailure(error.message);
      }
      throw error;
    }
    logger.info({ socialType, code: 2000 }, '[getAuthUser][请求社交平台]');
    if (goTrimSpace(user.uuid) === '') {
      throw authFailure('未获取到用户标识');
    }
    return user;
  }

  // ========== 社交用户 ==========

  getSocialUser(ts: TenantScope, id: bigint): Promise<SocialUserRow | null> {
    return this.repository.selectUserById(this.manager, ts, this.clock, id);
  }

  /**
   * Java authSocialUser 的保存部分：按 type + openid（取编号最小的一条）更新，否则插入。不保存可复用的授权材料：token 为
   * NULL、code 为空串、state 为 NULL，原始数据去掉凭据字段；昵称、头像超过列宽时截断，昵称为空时插入空串（Java 写库失败）。
   */
  private async saveSocialUser(
    manager: EntityManager,
    ts: TenantScope,
    socialType: number,
    user: AuthUser,
    operator: bigint | null,
  ): Promise<SocialUserRow> {
    const rawToken = rawTokenJson(user.token);
    const rawUser = rawUserInfoJson(user.rawUserInfo);
    const nickname = user.nickname === null ? null : clip(user.nickname, NICKNAME_MAX_CHARS);
    const avatar = user.avatar === null ? null : clip(user.avatar, AVATAR_MAX_CHARS);
    const existing = await this.repository.selectUserByTypeAndOpenid(manager, ts, this.clock, socialType, user.uuid);
    let id: bigint;
    if (existing !== null) {
      id = existing.id;
      const values: Record<string, unknown> = {
        type: socialType,
        code: '',
        state: null,
        token: null,
        openid: user.uuid,
        raw_token_info: rawToken,
        raw_user_info: rawUser,
        ...updateAudit(this.now(), operator),
      };
      setIfNotNull(values, 'nickname', nickname);
      setIfNotNull(values, 'avatar', avatar);
      await this.repository.updateUserById(manager, ts, id, values);
    } else {
      id = await this.repository.insertUser(manager, ts, {
        type: socialType,
        openid: user.uuid,
        token: null,
        raw_token_info: rawToken,
        nickname: nickname ?? '',
        avatar,
        raw_user_info: rawUser,
        code: '',
        state: null,
        ...insertAudit(this.now(), operator),
      });
    }
    const saved = await this.repository.selectUserById(manager, ts, this.clock, id);
    if (saved === null) {
      throw new SystemError('社交用户不能为空');
    }
    return saved;
  }

  /**
   * Java getSocialUserByCode（社交登录）：校验并消费 state、向平台换取用户并保存，再查绑定的用户编号（没有绑定时为 null）。
   * 不在事务里，与 Java 一致。未绑定时写一条 10 分钟的接续记录，供随后带同一 code、state 的账号密码登录在密码通过后取用。
   */
  async getSocialUserByCode(ts: TenantScope, userType: number, socialType: number, code: string, state: string): Promise<bigint | null> {
    const built = await this.buildAuthRequest(ts, socialType, userType, null);
    const user = await this.getAuthUser(ts, userType, socialType, built, code, state);
    const saved = await this.saveSocialUser(this.manager, ts, socialType, user, null);
    const boundUserId = await this.repository.selectOneBindUserId(this.manager, ts, userType, saved.id);
    if (boundUserId !== null) {
      return boundUserId;
    }
    const key = continuationKey(ts.insertId(), userType, socialType, code, state);
    await this.redis.set(key, encodeContinuation(saved.id, built.fingerprint), {
      expiration: { type: 'EX', value: CONTINUATION_TTL_SECONDS },
    });
    return null;
  }

  /**
   * Java bindSocialUser：取得社交用户后，在一个事务里锁定被绑定的用户（本租户、未删除、未禁用）、保存社交用户、删除该社交
   * 用户已有的绑定与该用户在同一平台的绑定，再插入新绑定。平台请求在事务外。返回 openid。
   */
  async bindSocialUser(
    ts: TenantScope,
    userId: bigint,
    userType: number,
    socialType: number,
    code: string,
    state: string,
    operator: bigint | null,
    purpose: BindPurpose,
  ): Promise<string> {
    const built = await this.buildAuthRequest(ts, socialType, userType, null);
    let continuedId: bigint | null = null;
    if (purpose === BindPurpose.FOR_LOGIN) {
      const value = await this.redis.getDel(continuationKey(ts.insertId(), userType, socialType, code, state));
      if (value !== null) {
        const record = decodeContinuation(String(value));
        if (record.clientFingerprint !== built.fingerprint) {
          throw authFailure('社交平台配置已变更，请重新授权');
        }
        continuedId = record.socialUserId;
      }
    }
    const fetched = continuedId === null ? await this.getAuthUser(ts, userType, socialType, built, code, state) : null;
    return transaction(this.dataSource, async (manager) => {
      const found = await this.users.lockForUpdate(manager, ts, userId);
      if (found === null) {
        throw exception(ErrorCodes.USER_NOT_EXISTS);
      }
      if (found.status === CommonStatus.DISABLE) {
        throw exception(ErrorCodes.USER_IS_DISABLE, found.nickname);
      }
      let socialUser: SocialUserRow;
      if (continuedId !== null) {
        const locked = await this.repository.selectUserById(manager, ts, this.clock, continuedId, true);
        if (locked === null) {
          throw authFailure('社交用户不存在，请重新授权');
        }
        socialUser = locked;
      } else {
        socialUser = await this.saveSocialUser(manager, ts, socialType, present(fetched, 'fetched'), operator);
      }
      await this.repository.deleteBindsBySocialUser(manager, ts, userType, socialUser.id);
      await this.repository.deleteBindsByUserAndSocialType(manager, ts, userType, userId, socialUser.type);
      await this.repository.insertBind(manager, ts, {
        user_id: userId,
        user_type: userType,
        social_type: socialUser.type,
        social_user_id: socialUser.id,
        ...insertAudit(this.now(), operator),
      });
      return socialUser.openid;
    });
  }

  /**
   * Java unbindSocialUser：按 type + openid 找社交用户（取编号最小的一条），找不到报 1_002_018_001；删除本人在该平台的全部
   * 绑定（同 Java）。type 或 openid 为 null 时同样找不到。
   */
  async unbindSocialUser(ts: TenantScope, userId: bigint, userType: number, socialType: number | null, openid: string | null): Promise<void> {
    if (socialType === null || openid === null) {
      throw exception(ErrorCodes.SOCIAL_USER_NOT_FOUND);
    }
    const found = await this.repository.selectUserByTypeAndOpenid(this.manager, ts, this.clock, socialType, openid);
    if (found === null) {
      throw exception(ErrorCodes.SOCIAL_USER_NOT_FOUND);
    }
    await this.repository.deleteBindsByUserAndSocialType(this.manager, ts, userType, userId, found.type);
  }

  /** Java getSocialUserList：用户的绑定 → 社交用户（按编号升序）。 */
  async getSocialUserList(ts: TenantScope, userId: bigint, userType: number): Promise<SocialUserRow[]> {
    const ids = await this.repository.selectBindSocialUserIds(this.manager, ts, userId, userType);
    return this.repository.selectUsersByIds(this.manager, ts, this.clock, ids);
  }

  getSocialUserPage(ts: TenantScope, req: SocialUserPageQuery): Promise<PageResult<SocialUserRow>> {
    return this.repository.selectUserPage(this.manager, ts, this.clock, req);
  }
}
