/**
 * 短信验证码（SmsCodeServiceImpl、SmsCodeRedisDAO），按 Go system/sms/code.go 移植。
 *
 * 与 Java 的差异（nodejs/AGENTS.md「短信」）：同一手机号的签发经 Redis 锁与 MySQL 命名锁（锁名带库名）串行（Java 先查最新一条再插入，
 * 并发签发都通过）；验证码绑定签发时的租户，校验时租户不一致报不存在；短信日志里的验证码遮蔽。
 */
import { randomBytes, randomInt } from 'node:crypto';

import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, updateAudit } from '../../../framework/db/columns.js';
import { DbSession, DbSessionTimeoutError } from '../../../framework/db/session.js';
import { ZoneClock } from '../../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../../framework/common/exception/service-exception.js';
import { parseJavaJson } from '../../../framework/common/util/json/json-value.js';
import { quoteJson } from '../../../framework/apilog/json.js';
import { getLogger } from '../../../framework/config/logger.js';
import { REDIS_CLIENT, type RedisClient } from '../../../framework/redis/redis.js';
import type { TenantScope } from '../../../framework/tenant/tenant-scope.js';
import { SMS_SCENE_TEMPLATE_CODES } from '../../enums/index.js';
import { ErrorCodes } from '../../enums/error-code.js';
import { SMS_CODE_CONFIG, type SmsCodeConfig } from './sms-code.config.js';
import { type SmsCode, SmsRepository } from '../sms.repository.js';
import { CODE_PARAM, SmsService } from '../sms.service.js';

const logger = getLogger('sms');

/** Redis 键（RedisKeyConstants）；签发锁是 Node（同 Go）增加的。 */
const keyValidateCount = (id: bigint): string => `sms_code_validate_count:${id}`;
const keySendIpCount = (day: string, ip: string): string => `sms_code_send_ip_count:${day}:${ip}`;
const keySendIpHourCount = (hour: string, ip: string): string => `sms_code_send_ip_hour_count:${hour}:${ip}`;
const keySendLock = (mobile: string): string => `sms_code_send_lock:${mobile}`;

/** 签发锁的有效期：远小于发送间隔（默认 1 分钟），进程中途退出时最多影响这段时间。 */
const SEND_LOCK_TTL_MS = 10_000;

/**
 * 持有中的签发锁：manager 绑定持锁的数据库会话，签发的读与写都经它执行；unlock 依次释放数据库锁、归还或废弃连接、删除 Redis 键，
 * 不抛错（失败只记警告），已写入的验证码照常发送。
 */
interface MobileLock {
  readonly manager: EntityManager;
  /** 会话是事务时（SQL Server）提交写入，失败时抛错、不发送验证码；其它数据库逐条自动提交，这里不做事。 */
  commit(): Promise<void>;
  unlock(): Promise<void>;
}

/** SmsCodeRedisDAO 的两段 Lua 脚本（原样）。 */
export const RESERVE_SCRIPT =
  "local count = redis.call('INCR', KEYS[1])\n" +
  'if count == 1 then\n' +
  "    redis.call('EXPIRE', KEYS[1], ARGV[2])\n" +
  'end\n' +
  'if count > tonumber(ARGV[1]) then\n' +
  "    redis.call('DECR', KEYS[1])\n" +
  '    return 0\n' +
  'end\n' +
  'return 1\n';
export const RELEASE_SCRIPT =
  "if tonumber(redis.call('GET', KEYS[1]) or '0') > 0 then\n" +
  "    return redis.call('DECR', KEYS[1])\n" +
  'end\n' +
  'return 0\n';
/** 只删除自己持有的签发锁。 */
const UNLOCK_SCRIPT = "if redis.call('GET', KEYS[1]) == ARGV[1] then\n" + "    return redis.call('DEL', KEYS[1])\n" + 'end\n' + 'return 0\n';

/** String.format("%0" + endCode 的位数 + "d", code)。 */
export function formatSmsCode(code: number, endCode: number): string {
  return String(code).padStart(String(endCode).length, '0');
}

/** 验证码绑定的租户：须为真实租户（编号大于 0）。忽略租户的上下文没有可绑定的租户，按系统异常拒绝。 */
function codeTenantId(scope: TenantScope): bigint {
  const id = scope.id;
  if (id === null || id <= 0n) {
    throw new SystemError('短信验证码需要真实租户');
  }
  return id;
}

@Injectable()
export class SmsCodeService {
  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(SmsRepository) private readonly repository: SmsRepository,
    @Inject(SmsService) private readonly sms: SmsService,
    @Inject(REDIS_CLIENT) private readonly redis: RedisClient,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(SMS_CODE_CONFIG) private readonly config: SmsCodeConfig,
  ) {}

  private async tryReserve(key: string, limit: number, ttlMs: number): Promise<boolean> {
    const result = await this.redis.eval(RESERVE_SCRIPT, {
      keys: [key],
      arguments: [String(limit), String(Math.floor(ttlMs / 1000))],
    });
    return Number(result) === 1;
  }

  private async release(key: string): Promise<void> {
    await this.redis.eval(RELEASE_SCRIPT, { keys: [key], arguments: [] });
  }

  /**
   * 同一手机号的签发串行：发送间隔与当日条数是「先查最新一条、再插入」，并发签发时 Java 会都通过。没拿到锁说明同一手机号
   * 正在签发，返回 null（按发送过快处理）。
   *
   * Redis 锁 10 秒过期，读、判断、写库排队超过租期时后来者能拿到它，所以再取 MySQL 命名锁（`SmsRepository#tryLockMobile`，
   * 锁名带库名）：独占连接池的一条连接，不按时间过期，被占用时立即按发送过快处理。签发的读与写都在这个会话上执行，写入自动提交后
   * 才释放；会话中断时锁随之收回，这个会话上的写入也失败，失去锁的持有者不会再写入。
   *
   * 连接只在确认会话里没有命名锁时归还连接池（GET_LOCK 返回 0，或 RELEASE_ALL_LOCKS 恰好释放 1 个）；GET_LOCK 报错、返回 NULL、
   * 释放报错或个数不对时废弃连接，服务端随会话结束收回锁，不会让池里的连接带着锁被别的请求借走。GET_LOCK 与 RELEASE_ALL_LOCKS
   * 各自限时（`lockStatementTimeoutMs`），连接无响应时到期废弃：取锁按系统异常失败，释放则照常发送已写入的验证码。
   *
   * OceanBase 上几个会话首次并发 GET_LOCK 同一名字时可能都返回 1。等连接超过租期时后来者会与这里同时取锁，所以取到后再确认
   * 租期还是自己的，已失去就按发送过快处理：确认时租期仍在，后来者只能在这次 GET_LOCK 完成之后才开始取锁，不再是首次并发。
   */
  private async lockMobile(mobile: string): Promise<MobileLock | null> {
    const key = keySendLock(mobile);
    const token = randomBytes(16).toString('hex');
    const locked = await this.redis.set(key, token, { condition: 'NX', expiration: { type: 'PX', value: SEND_LOCK_TTL_MS } });
    if (locked === null) {
      return null;
    }
    const unlockRedis = async (): Promise<void> => {
      try {
        await this.redis.eval(UNLOCK_SCRIPT, { keys: [key], arguments: [token] });
      } catch (error) {
        logger.warn({ err: error }, '[createSmsCode][释放签发锁失败]');
      }
    };
    let session: DbSession;
    try {
      session = await DbSession.open(this.dataSource);
    } catch (error) {
      await unlockRedis();
      throw error;
    }
    let acquired: boolean;
    let leaseLost = false;
    try {
      acquired = await session.within(this.config.lockStatementTimeoutMs, (manager) => this.repository.tryLockMobile(manager, mobile));
      if (acquired && (await this.redis.get(key)) !== token) {
        leaseLost = await session.within(this.config.lockStatementTimeoutMs, (manager) => this.repository.isOceanBase(manager));
      }
    } catch (error) {
      // 语句报错、连接中断、到期无响应时服务端可能已经取到锁而响应丢失；NULL 是服务端出错。都不把连接还给连接池，原错误照常抛出（系统异常）
      await this.closeSession(session, false);
      await unlockRedis();
      throw error;
    }
    if (!acquired || leaseLost) {
      await this.closeSession(session, !acquired || (await this.releaseSessionLocks(session)));
      await unlockRedis();
      return null;
    }
    return {
      manager: session.manager,
      commit: async () => {
        if (session.transactional) {
          await session.within(this.config.lockStatementTimeoutMs, () => session.commit());
        }
      },
      unlock: async () => {
        await this.closeSession(session, await this.releaseSessionLocks(session));
        await unlockRedis();
      },
    };
  }

  /**
   * 释放持锁会话上的命名锁，恰好释放 1 个时返回 true；报错、个数不对或到期无响应只记警告（不带手机号与锁名），由调用方废弃连接
   * （到期时 within 已经废弃）。会话是事务时锁随事务结束释放，提交后已没有锁，没有提交的在这里回滚。
   */
  private async releaseSessionLocks(session: DbSession): Promise<boolean> {
    try {
      if (session.transactional) {
        await session.within(this.config.lockStatementTimeoutMs, () => session.rollback());
        return true;
      }
      const released = await session.within(this.config.lockStatementTimeoutMs, (manager) => this.repository.releaseSessionLocks(manager));
      if (released === 1) {
        return true;
      }
      logger.warn({ released }, '[createSmsCode][释放签发的数据库锁个数异常，废弃连接]');
    } catch (error) {
      if (error instanceof DbSessionTimeoutError) {
        logger.warn({ err: error }, '[createSmsCode][释放签发的数据库锁超时，已废弃连接]');
      } else {
        logger.warn({ err: error }, '[createSmsCode][释放签发的数据库锁失败，废弃连接]');
      }
    }
    return false;
  }

  /** 会话干净时归还连接，否则废弃；不抛错，已写入的验证码不因此不发送。 */
  private async closeSession(session: DbSession, clean: boolean): Promise<void> {
    try {
      await (clean ? session.release() : session.discard());
    } catch (error) {
      logger.warn({ err: error }, clean ? '[createSmsCode][归还数据库连接失败]' : '[createSmsCode][废弃数据库连接失败]');
    }
  }

  /**
   * SmsCodeServiceImpl#sendSmsCode：创建验证码记录后按场景的模板发送（参数 code，短信日志里遮蔽）。不在事务里：发送失败时
   * 验证码记录与 IP 额度保留（同 Java）。验证码绑定 scope 的租户。
   */
  async sendSmsCode(scope: TenantScope, operator: bigint | null, mobile: string, scene: number, ip: string): Promise<void> {
    const templateCode = SMS_SCENE_TEMPLATE_CODES.get(scene);
    if (templateCode === undefined) {
      throw new SystemError(`验证码场景(${scene}) 查找不到配置`);
    }
    const tenantId = codeTenantId(scope);
    const code = await this.createSmsCode(operator, tenantId, mobile, scene, ip);
    const params = parseJavaJson(`{"${CODE_PARAM}":${quoteJson(code)}}`);
    await this.sms.sendSingleSms(operator, mobile, null, null, templateCode, params, CODE_PARAM);
  }

  /**
   * SmsCodeServiceImpl#createSmsCode：发送间隔按手机号 + 场景，当日条数按手机号（都跨租户，不因租户绑定放宽），再依次占用
   * IP 当日与当前小时的额度（小时额度不足时归还当日额度）。同一手机号的签发串行。
   */
  private async createSmsCode(operator: bigint | null, tenantId: bigint, mobile: string, scene: number, ip: string): Promise<string> {
    const cfg = this.config;
    const lock = await this.lockMobile(mobile);
    if (lock === null) {
      throw exception(ErrorCodes.SMS_CODE_SEND_TOO_FAST);
    }
    try {
      const manager = lock.manager;
      const last = await this.repository.selectLastCode(manager, this.clock, mobile, null);
      const lastScene = last !== null && last.scene !== scene ? await this.repository.selectLastCode(manager, this.clock, mobile, scene) : last;
      const now = new Date();
      if (lastScene !== null && now.getTime() - lastScene.createTime.getTime() < cfg.sendFrequencyMs) {
        throw exception(ErrorCodes.SMS_CODE_SEND_TOO_FAST);
      }
      const nowText = this.clock.format(now);
      const lastToday = last !== null && this.clock.format(last.createTime).slice(0, 10) === nowText.slice(0, 10);
      if (lastToday && last.todayIndex >= cfg.sendMaximumPerDay) {
        throw exception(ErrorCodes.SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_DAY);
      }
      const day = nowText.slice(0, 10).replaceAll('-', '');
      const dayKey = keySendIpCount(day, ip);
      if (!(await this.tryReserve(dayKey, cfg.sendMaximumPerIpPerDay, 24 * 3_600_000))) {
        throw exception(ErrorCodes.SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_DAY);
      }
      const hourKey = keySendIpHourCount(day + nowText.slice(11, 13), ip);
      if (!(await this.tryReserve(hourKey, cfg.sendMaximumPerIpPerHour, 3_600_000))) {
        await this.release(dayKey);
        throw exception(ErrorCodes.SMS_CODE_EXCEED_SEND_MAXIMUM_QUANTITY_PER_IP_PER_HOUR);
      }
      const code = formatSmsCode(randomInt(cfg.beginCode, cfg.endCode + 1), cfg.endCode);
      await this.repository.insertCode(manager, {
        mobile,
        code,
        scene,
        today_index: lastToday ? last.todayIndex + 1 : 1,
        create_ip: ip,
        used: 0,
        tenant_id: tenantId,
        ...insertAudit(this.clock.format(new Date()), operator),
      });
      await lock.commit();
      return code;
    } finally {
      await lock.unlock();
    }
  }

  /**
   * SmsCodeServiceImpl#useSmsCode：校验后按「未使用」条件认领，并发认领时只有一个成功、其余报已使用。manager 为调用方的
   * 事务（Java 找回密码的 @Transactional），缺省时直接执行。认领条件同时带手机号、场景与签发租户，校验与认领之间行的身份
   * 不变。
   */
  async useSmsCode(
    scope: TenantScope,
    operator: bigint | null,
    mobile: string,
    code: string,
    scene: number,
    usedIp: string,
    manager: EntityManager = this.dataSource.manager,
  ): Promise<void> {
    const tenantId = codeTenantId(scope);
    const last = await this.validateSmsCode(manager, tenantId, mobile, code, scene);
    const now = this.clock.format(new Date());
    const updated = await this.repository.claimCode(
      manager,
      { id: last.id, tenantId, mobile, scene },
      { used: 1, used_time: now, used_ip: usedIp, ...updateAudit(now, operator) },
    );
    if (updated === 0) {
      throw exception(ErrorCodes.SMS_CODE_USED);
    }
  }

  /**
   * SmsCodeServiceImpl#validateSmsCode0：只认该手机号与场景最新的一条（跨租户取，新签发的使其它租户之前的失效，同 Java）；
   * 签发租户不一致时报不存在，先于过期、已使用与错误次数（其它租户看不到它的状态，也不会耗尽它的错误次数），租户为 0 的旧行
   * （Java 写入）在任何租户都不通过；再先过期、已使用，然后预占一次校验次数（达到上限报 1_002_014_006），验证码不对时保留
   * 这次次数、对时归还。
   */
  private async validateSmsCode(manager: EntityManager, tenantId: bigint, mobile: string, code: string, scene: number): Promise<SmsCode> {
    const cfg = this.config;
    const last = await this.repository.selectLastCode(manager, this.clock, mobile, scene);
    if (last === null || last.tenantId !== tenantId) {
      throw exception(ErrorCodes.SMS_CODE_NOT_FOUND);
    }
    if (Date.now() - last.createTime.getTime() >= cfg.expireTimesMs) {
      throw exception(ErrorCodes.SMS_CODE_EXPIRED);
    }
    if (last.used === 1) {
      throw exception(ErrorCodes.SMS_CODE_USED);
    }
    const key = keyValidateCount(last.id);
    if (!(await this.tryReserve(key, cfg.validateMaximumQuantity, cfg.expireTimesMs))) {
      throw exception(ErrorCodes.SMS_CODE_EXCEED_VALIDATE_MAXIMUM_QUANTITY);
    }
    if (last.code !== code) {
      throw exception(ErrorCodes.SMS_CODE_NOT_FOUND);
    }
    await this.release(key);
    return last;
  }
}
