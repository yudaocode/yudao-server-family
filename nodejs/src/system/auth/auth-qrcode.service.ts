/**
 * 扫码登录二维码（AdminAuthQrcodeServiceImpl 与 AdminAuthQrcodeRedisDAO），按 Go system/auth/qrcode.go 移植。一个 Hash
 * 保存状态、用户编号和领取凭证的 SHA-256 摘要，固定 180 秒过期；三段 Lua 与 Java 逐字相同。
 */
import { createHash, randomUUID } from 'node:crypto';

import { Inject, Injectable } from '@nestjs/common';

import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import type { TenantScope } from '../../framework/tenant/tenant-scope.js';
import { ErrorCodes } from '../error-code.js';

/** AdminAuthQrcodeServiceImpl.QRCODE_PREFIX：手机端识别登录二维码的前缀，不含领取凭证。 */
const QRCODE_PREFIX = 'YuDaoLogin:';

/** AdminAuthQrcodeRedisDAO.EXPIRE_TIME（秒）。 */
export const QRCODE_EXPIRE_SECONDS = 180;

/** AuthQrcodeStatusEnum：等待手机确认、手机已确认等待电脑领取。 */
export const AuthQrcodeStatus = {
  WAITING: 0,
  CONFIRMED: 1,
} as const;

/** 创建等待确认的二维码并原子设置过期时间；已有编号不覆盖。ARGV：等待状态、凭证摘要、有效秒数。 */
export const QRCODE_CREATE_SCRIPT =
  "if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end\n" +
  "redis.call('HSET', KEYS[1], 'status', ARGV[1], 'secretHash', ARGV[2])\n" +
  "redis.call('EXPIRE', KEYS[1], ARGV[3])\n" +
  'return 1\n';

/** 等待确认时绑定用户；同一用户重复确认直接返回，其他用户不能覆盖；不刷新 TTL。ARGV：用户编号、等待状态、确认状态。 */
export const QRCODE_CONFIRM_SCRIPT =
  "local status = redis.call('HGET', KEYS[1], 'status')\n" +
  'if not status then return nil end\n' +
  "if status == ARGV[3] then return redis.call('HGET', KEYS[1], 'userId') end\n" +
  'if status ~= ARGV[2] then return nil end\n' +
  "redis.call('HSET', KEYS[1], 'userId', ARGV[1], 'status', ARGV[3])\n" +
  'return ARGV[1]\n';

/** 校验领取凭证，返回状态和用户；已确认时原子删除，只能领取一次。ARGV：凭证摘要、等待状态、确认状态。 */
export const QRCODE_POLL_SCRIPT =
  "if redis.call('HGET', KEYS[1], 'secretHash') ~= ARGV[1] then return {} end\n" +
  "local status = redis.call('HGET', KEYS[1], 'status')\n" +
  'if status == ARGV[2] then return {status} end\n' +
  'if status ~= ARGV[3] then return {} end\n' +
  "local userId = redis.call('HGET', KEYS[1], 'userId')\n" +
  'if not userId then return {} end\n' +
  "redis.call('DEL', KEYS[1])\n" +
  'return {status, userId}\n';

/** RedisKeyConstants.AUTH_QRCODE（auth_qrcode:{qrcodeId}），有租户上下文时追加 :{tenantId}。 */
export function qrcodeKey(scope: TenantScope, qrcodeId: string): string {
  const key = `auth_qrcode:${qrcodeId}`;
  return scope.id === null ? key : `${key}:${scope.id}`;
}

/** hutool DigestUtil#sha256Hex（UTF-8，小写十六进制）。 */
export function sha256Hex(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

/** hutool IdUtil#simpleUUID：随机 UUID 去掉连字符。 */
function simpleUUID(): string {
  return randomUUID().replaceAll('-', '');
}

export interface AuthQrcodeCreateRespVO {
  qrcodeId: string;
  secret: string;
  qrContent: string;
  expiresIn: number;
}

/** 领取结果：等待时 userId 为 null。 */
export interface QrcodePollResult {
  status: number;
  userId: bigint | null;
}

@Injectable()
export class AuthQrcodeService {
  constructor(@Inject(REDIS_CLIENT) private readonly redis: RedisClient) {}

  /** AdminAuthQrcodeServiceImpl#createAuthQrcode：编号与领取凭证各是一个 simpleUUID，Redis 只存凭证摘要。 */
  async createAuthQrcode(scope: TenantScope): Promise<AuthQrcodeCreateRespVO> {
    const qrcodeId = simpleUUID();
    const secret = simpleUUID();
    const created = await this.redis.eval(QRCODE_CREATE_SCRIPT, {
      keys: [qrcodeKey(scope, qrcodeId)],
      arguments: [String(AuthQrcodeStatus.WAITING), sha256Hex(secret), String(QRCODE_EXPIRE_SECONDS)],
    });
    if (Number(created) !== 1) {
      throw exception(ErrorCodes.AUTH_QRCODE_INVALID);
    }
    return { qrcodeId, secret, qrContent: QRCODE_PREFIX + qrcodeId, expiresIn: QRCODE_EXPIRE_SECONDS };
  }

  /** AdminAuthQrcodeRedisDAO#confirm：过期或已领取报 1_002_000_009，已被别的用户确认报 1_002_000_010，同一用户重复确认成功。 */
  async confirmAuthQrcode(scope: TenantScope, qrcodeId: string, userId: bigint): Promise<void> {
    const user = String(userId);
    const confirmed = await this.redis.eval(QRCODE_CONFIRM_SCRIPT, {
      keys: [qrcodeKey(scope, qrcodeId)],
      arguments: [user, String(AuthQrcodeStatus.WAITING), String(AuthQrcodeStatus.CONFIRMED)],
    });
    if (confirmed === null) {
      throw exception(ErrorCodes.AUTH_QRCODE_INVALID);
    }
    if (String(confirmed) !== user) {
      throw exception(ErrorCodes.AUTH_QRCODE_ALREADY_CONFIRMED);
    }
  }

  /** AdminAuthQrcodeRedisDAO#poll：过期、已领取或凭证不正确时报 1_002_000_009；已确认时随领取删除。 */
  async pollAuthQrcode(scope: TenantScope, qrcodeId: string, secret: string): Promise<QrcodePollResult> {
    const result = await this.redis.eval(QRCODE_POLL_SCRIPT, {
      keys: [qrcodeKey(scope, qrcodeId)],
      arguments: [sha256Hex(secret), String(AuthQrcodeStatus.WAITING), String(AuthQrcodeStatus.CONFIRMED)],
    });
    if (!Array.isArray(result) || result.length === 0) {
      throw exception(ErrorCodes.AUTH_QRCODE_INVALID);
    }
    if (String(result[0]) === String(AuthQrcodeStatus.WAITING)) {
      return { status: AuthQrcodeStatus.WAITING, userId: null };
    }
    const userId = result[1];
    if (result.length < 2 || !/^-?\d+$/.test(String(userId))) {
      throw new SystemError(`扫码登录的领取结果缺少用户编号：${JSON.stringify(result.map(String))}`);
    }
    return { status: AuthQrcodeStatus.CONFIRMED, userId: BigInt(String(userId)) };
  }
}
