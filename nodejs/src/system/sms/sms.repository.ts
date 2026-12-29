/**
 * 短信渠道、模板、日志与验证码的表访问（SmsChannelMapper、SmsTemplateMapper、SmsLogMapper、SmsCodeMapper）。
 * 四个 DO 都标注 @TenantIgnore：查询与写入不带租户条件；验证码行的 tenant_id 由 SmsCodeService 显式写入并比对。
 */
import { Injectable } from '@nestjs/common';
import type { DataSource, EntityManager, ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import {
  executeUpdate,
  insertRow,
  isPostgres,
  isSqlServer,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectCount, selectPage, whereIn } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { applyTenant, TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** 四个短信 DO 的 @TenantIgnore。 */
export const SMS_SCOPE = TenantScope.ignore('短信渠道、模板、日志、验证码的 DO 都标注 @TenantIgnore');

export const SMS_CHANNEL_COLUMNS = ['id', 'signature', 'code', 'status', 'remark', 'api_key', 'api_secret', 'callback_url'];
export const SMS_TEMPLATE_COLUMNS = [
  'id',
  'type',
  'status',
  'code',
  'name',
  'content',
  'params',
  'remark',
  'api_template_id',
  'channel_id',
  'channel_code',
];
export const SMS_LOG_COLUMNS = [
  'id',
  'channel_id',
  'channel_code',
  'template_id',
  'template_code',
  'template_type',
  'template_content',
  'template_params',
  'api_template_id',
  'mobile',
  'user_id',
  'user_type',
  'send_status',
  'send_time',
  'api_send_code',
  'api_send_msg',
  'api_request_id',
  'api_serial_no',
  'receive_status',
  'receive_time',
  'api_receive_code',
  'api_receive_msg',
];

/**
 * 同一手机号签发的 MySQL 命名锁名，由服务端按当前会话计算：前缀加「库名:手机号」的 SHA-1，共 60 个字符（上限 64）。命名锁在整个
 * MySQL 服务器上共享，带上库名后，共用一台服务器的不同应用库互不影响，同一个库的同一手机号仍然互斥（同 PHP SmsCodeRepository）。
 * 绑定参数是手机号。
 */
export const SMS_SEND_LOCK_NAME_SQL = "CONCAT('yudao:sms_code_send:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?)))";

/** openGauss 5、MogDB、GaussDB 与 Vastbase 缺少 hashtextextended，取锁名 MD5 的前 64 位。TypeORM 对它们保留 version() 原文。 */
export function smsSendLockKeyPg(source: DataSource): string {
  const name = "'yudao:sms_code_send:' || CAST($1 AS VARCHAR)";
  return /\b(openGauss|MogDB|GaussDB|Vastbase)\b/i.test(source.driver.version ?? '')
    ? `('x' || substr(md5(${name}), 1, 16))::bit(64)::bigint`
    : `hashtextextended(${name}, 0)`;
}

export const SMS_CODE_COLUMNS = ['id', 'mobile', 'code', 'scene', 'create_ip', 'today_index', 'used', 'used_time', 'used_ip', 'tenant_id'];

/** SmsChannelDO。 */
export interface SmsChannel {
  id: bigint;
  signature: string;
  code: string;
  status: number;
  remark: string | null;
  apiKey: string;
  apiSecret: string | null;
  callbackUrl: string | null;
  createTime: Date;
}

/** SmsTemplateDO。params 是库里的 JSON 文本。 */
export interface SmsTemplate {
  id: bigint;
  type: number;
  status: number;
  code: string;
  name: string;
  content: string;
  params: string | null;
  remark: string | null;
  apiTemplateId: string;
  channelId: bigint;
  channelCode: string;
  createTime: Date;
}

/** SmsLogDO。templateParams 是库里的 JSON 文本。 */
export interface SmsLog {
  id: bigint;
  channelId: bigint;
  channelCode: string;
  templateId: bigint;
  templateCode: string;
  templateType: number;
  templateContent: string;
  templateParams: string | null;
  apiTemplateId: string;
  mobile: string;
  userId: bigint | null;
  userType: number | null;
  sendStatus: number;
  sendTime: Date | null;
  apiSendCode: string | null;
  apiSendMsg: string | null;
  apiRequestId: string | null;
  apiSerialNo: string | null;
  receiveStatus: number;
  receiveTime: Date | null;
  apiReceiveCode: string | null;
  apiReceiveMsg: string | null;
  createTime: Date;
}

/** SmsCodeDO。 */
export interface SmsCode {
  id: bigint;
  mobile: string;
  code: string;
  scene: number;
  createIp: string;
  todayIndex: number;
  used: number;
  tenantId: bigint;
  createTime: Date;
}

function dateOrNull(value: unknown, clock: ZoneClock): Date | null {
  return value === null || value === undefined ? null : clock.parse(String(value));
}

function toChannel(row: Row, clock: ZoneClock): SmsChannel {
  return {
    id: toBigInt(row.id),
    signature: String(row.signature),
    code: String(row.code),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    apiKey: String(row.api_key),
    apiSecret: toStringOrNull(row.api_secret),
    callbackUrl: toStringOrNull(row.callback_url),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toTemplate(row: Row, clock: ZoneClock): SmsTemplate {
  return {
    id: toBigInt(row.id),
    type: toInt(row.type),
    status: toInt(row.status),
    code: String(row.code),
    name: String(row.name),
    content: String(row.content),
    params: toStringOrNull(row.params),
    remark: toStringOrNull(row.remark),
    apiTemplateId: String(row.api_template_id),
    channelId: toBigInt(row.channel_id),
    channelCode: String(row.channel_code),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toLog(row: Row, clock: ZoneClock): SmsLog {
  return {
    id: toBigInt(row.id),
    channelId: toBigInt(row.channel_id),
    channelCode: String(row.channel_code),
    templateId: toBigInt(row.template_id),
    templateCode: String(row.template_code),
    templateType: toInt(row.template_type),
    templateContent: String(row.template_content),
    templateParams: toStringOrNull(row.template_params),
    apiTemplateId: String(row.api_template_id),
    mobile: String(row.mobile),
    userId: toBigIntOrNull(row.user_id),
    userType: row.user_type === null || row.user_type === undefined ? null : toInt(row.user_type),
    sendStatus: toInt(row.send_status),
    sendTime: dateOrNull(row.send_time, clock),
    apiSendCode: toStringOrNull(row.api_send_code),
    apiSendMsg: toStringOrNull(row.api_send_msg),
    apiRequestId: toStringOrNull(row.api_request_id),
    apiSerialNo: toStringOrNull(row.api_serial_no),
    receiveStatus: toInt(row.receive_status),
    receiveTime: dateOrNull(row.receive_time, clock),
    apiReceiveCode: toStringOrNull(row.api_receive_code),
    apiReceiveMsg: toStringOrNull(row.api_receive_msg),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toCode(row: Row, clock: ZoneClock): SmsCode {
  return {
    id: toBigInt(row.id),
    mobile: String(row.mobile),
    code: String(row.code),
    scene: toInt(row.scene),
    createIp: String(row.create_ip),
    todayIndex: toInt(row.today_index),
    used: toInt(row.used),
    tenantId: toBigInt(row.tenant_id),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** SmsChannelPageReqVO。 */
export interface SmsChannelPageQuery {
  page: PageParam;
  status: number | null;
  signature: string | null;
  createTime: TimeRange;
}

/** SmsTemplatePageReqVO。 */
export interface SmsTemplatePageQuery {
  page: PageParam;
  type: number | null;
  status: number | null;
  code: string | null;
  content: string | null;
  apiTemplateId: string | null;
  channelId: bigint | null;
  createTime: TimeRange;
}

/** SmsLogPageReqVO。 */
export interface SmsLogPageQuery {
  page: PageParam;
  channelId: bigint | null;
  templateId: bigint | null;
  mobile: string | null;
  sendStatus: number | null;
  sendTime: TimeRange;
  receiveStatus: number | null;
  receiveTime: TimeRange;
}

const CHANNEL = 'c';
const TEMPLATE = 't';
const LOG = 'l';
const CODE = 's';

@Injectable()
export class SmsRepository {
  private select(manager: EntityManager, table: string, alias: string): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(table, alias), SMS_SCOPE, alias), alias);
  }

  private update(manager: EntityManager, table: string): UpdateQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().update(table), SMS_SCOPE));
  }

  /** selectOne：多于一行时按系统异常（Java TooManyResultsException）。 */
  private static one<T>(rows: T[], what: string): T | null {
    if (rows.length > 1) {
      throw new SystemError(`${what} 有多行（selectOne 返回多行）`);
    }
    return rows[0] ?? null;
  }

  /** 按编号取最多一行（主键顺序）。 */
  private async byId<T>(
    manager: EntityManager,
    table: string,
    alias: string,
    columns: readonly string[],
    id: bigint,
    convert: (row: Row) => T,
  ): Promise<T | null> {
    const rows = await this.select(manager, table, alias)
      .select(selectColumns(alias, [...columns, 'create_time']))
      .andWhere(`${alias}.id = :id`, { id: sqlValue(id) })
      .orderBy(`${alias}.id`, 'ASC')
      .limit(1)
      .getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : convert(row);
  }

  private markDeletedByIds(manager: EntityManager, table: string, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    if (ids.length === 0) {
      return Promise.resolve(0);
    }
    return markDeleted(whereIn(applyTenant(manager.createQueryBuilder().update(table), SMS_SCOPE), 'id', ids), audit);
  }

  // ========== 短信渠道 ==========

  selectChannel(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<SmsChannel | null> {
    return this.byId(manager, Tables.SMS_CHANNEL, CHANNEL, SMS_CHANNEL_COLUMNS, id, (row) => toChannel(row, clock));
  }

  /** 全部渠道（含关闭的），按编号排序。 */
  async selectChannelList(manager: EntityManager, clock: ZoneClock): Promise<SmsChannel[]> {
    const rows = await this.select(manager, Tables.SMS_CHANNEL, CHANNEL)
      .select(selectColumns(CHANNEL, [...SMS_CHANNEL_COLUMNS, 'create_time']))
      .orderBy(`${CHANNEL}.id`, 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toChannel(row, clock));
  }

  /** SmsChannelMapper#selectPage：signature 模糊、status 相等、创建时间区间，按 id 倒序。 */
  selectChannelPage(manager: EntityManager, clock: ZoneClock, req: SmsChannelPageQuery): Promise<PageResult<SmsChannel>> {
    return selectPage(
      () => {
        const query = likeIfPresent(this.select(manager, Tables.SMS_CHANNEL, CHANNEL), `${CHANNEL}.signature`, req.signature);
        eqIfPresent(query, `${CHANNEL}.status`, req.status);
        return betweenIfPresent(query, `${CHANNEL}.create_time`, req.createTime);
      },
      selectColumns(CHANNEL, [...SMS_CHANNEL_COLUMNS, 'create_time']),
      [[`${CHANNEL}.id`, 'DESC']],
      req.page,
      (row) => toChannel(row, clock),
    );
  }

  insertChannel(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SMS_CHANNEL, values);
  }

  updateChannel(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, Tables.SMS_CHANNEL).andWhere('id = :id', { id: sqlValue(id) }), values);
  }

  deleteChannels(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return this.markDeletedByIds(manager, Tables.SMS_CHANNEL, ids, audit);
  }

  // ========== 短信模板 ==========

  selectTemplate(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<SmsTemplate | null> {
    return this.byId(manager, Tables.SMS_TEMPLATE, TEMPLATE, SMS_TEMPLATE_COLUMNS, id, (row) => toTemplate(row, clock));
  }

  /** SmsTemplateMapper#selectByCode（selectOne）。 */
  async selectTemplateByCode(manager: EntityManager, clock: ZoneClock, code: string): Promise<SmsTemplate | null> {
    const rows = await this.select(manager, Tables.SMS_TEMPLATE, TEMPLATE)
      .select(selectColumns(TEMPLATE, [...SMS_TEMPLATE_COLUMNS, 'create_time']))
      .andWhere(`${TEMPLATE}.code = :code`, { code })
      .orderBy(`${TEMPLATE}.id`, 'ASC')
      .limit(2)
      .getRawMany<Row>();
    return SmsRepository.one(
      rows.map((row) => toTemplate(row, clock)),
      `短信模板编码 ${JSON.stringify(code)}`,
    );
  }

  /** SmsTemplateMapper#selectCountByChannelId。 */
  countTemplatesByChannel(manager: EntityManager, channelId: bigint): Promise<bigint> {
    return selectCount(this.select(manager, Tables.SMS_TEMPLATE, TEMPLATE).andWhere(`${TEMPLATE}.channel_id = :channelId`, { channelId: sqlValue(channelId) }));
  }

  /** SmsTemplateMapper#selectPage：type、status 相等，code、content、apiTemplateId 模糊，channelId 相等，创建时间区间。 */
  selectTemplatePage(manager: EntityManager, clock: ZoneClock, req: SmsTemplatePageQuery): Promise<PageResult<SmsTemplate>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, Tables.SMS_TEMPLATE, TEMPLATE), `${TEMPLATE}.type`, req.type);
        eqIfPresent(query, `${TEMPLATE}.status`, req.status);
        likeIfPresent(query, `${TEMPLATE}.code`, req.code);
        likeIfPresent(query, `${TEMPLATE}.content`, req.content);
        likeIfPresent(query, `${TEMPLATE}.api_template_id`, req.apiTemplateId);
        eqIfPresent(query, `${TEMPLATE}.channel_id`, req.channelId);
        return betweenIfPresent(query, `${TEMPLATE}.create_time`, req.createTime);
      },
      selectColumns(TEMPLATE, [...SMS_TEMPLATE_COLUMNS, 'create_time']),
      [[`${TEMPLATE}.id`, 'DESC']],
      req.page,
      (row) => toTemplate(row, clock),
    );
  }

  /** SmsTemplateMapper#selectListByStatus（主键顺序）。 */
  async selectTemplatesByStatus(manager: EntityManager, clock: ZoneClock, status: number): Promise<SmsTemplate[]> {
    const rows = await this.select(manager, Tables.SMS_TEMPLATE, TEMPLATE)
      .select(selectColumns(TEMPLATE, [...SMS_TEMPLATE_COLUMNS, 'create_time']))
      .andWhere(`${TEMPLATE}.status = :status`, { status })
      .orderBy(`${TEMPLATE}.id`, 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toTemplate(row, clock));
  }

  insertTemplate(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SMS_TEMPLATE, values);
  }

  updateTemplate(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, Tables.SMS_TEMPLATE).andWhere('id = :id', { id: sqlValue(id) }), values);
  }

  deleteTemplates(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return this.markDeletedByIds(manager, Tables.SMS_TEMPLATE, ids, audit);
  }

  // ========== 短信日志 ==========

  selectLog(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<SmsLog | null> {
    return this.byId(manager, Tables.SMS_LOG, LOG, SMS_LOG_COLUMNS, id, (row) => toLog(row, clock));
  }

  /** SmsLogMapper#selectByApiSerialNo（selectOne），限定渠道编码。 */
  async selectLogIdBySerialNo(manager: EntityManager, serialNo: string, channelCode: string): Promise<bigint | null> {
    const rows = await this.select(manager, Tables.SMS_LOG, LOG)
      .select(`${LOG}.id`, 'id')
      .andWhere(`${LOG}.api_serial_no = :serialNo`, { serialNo })
      .andWhere(`${LOG}.channel_code = :channelCode`, { channelCode })
      .orderBy(`${LOG}.id`, 'ASC')
      .limit(2)
      .getRawMany<Row>();
    const row = SmsRepository.one(rows, `短信日志流水号 ${JSON.stringify(serialNo)}`);
    return row === null ? null : toBigInt(row.id);
  }

  /** SmsLogMapper#selectPage。 */
  selectLogPage(manager: EntityManager, clock: ZoneClock, req: SmsLogPageQuery): Promise<PageResult<SmsLog>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, Tables.SMS_LOG, LOG), `${LOG}.channel_id`, req.channelId);
        eqIfPresent(query, `${LOG}.template_id`, req.templateId);
        likeIfPresent(query, `${LOG}.mobile`, req.mobile);
        eqIfPresent(query, `${LOG}.send_status`, req.sendStatus);
        betweenIfPresent(query, `${LOG}.send_time`, req.sendTime);
        eqIfPresent(query, `${LOG}.receive_status`, req.receiveStatus);
        return betweenIfPresent(query, `${LOG}.receive_time`, req.receiveTime);
      },
      selectColumns(LOG, [...SMS_LOG_COLUMNS, 'create_time']),
      [[`${LOG}.id`, 'DESC']],
      req.page,
      (row) => toLog(row, clock),
    );
  }

  insertLog(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SMS_LOG, values);
  }

  /** 按编号更新日志；channelCode 不为 null 时同时限定渠道编码。 */
  updateLog(manager: EntityManager, id: bigint, channelCode: string | null, values: Record<string, unknown>): Promise<number> {
    const query = this.update(manager, Tables.SMS_LOG).andWhere('id = :id', { id: sqlValue(id) });
    if (channelCode !== null) {
      query.andWhere('channel_code = :channelCode', { channelCode });
    }
    return executeUpdate(query, values);
  }

  // ========== 短信验证码 ==========

  /** SmsCodeMapper#selectLastByMobile：手机号（与场景）最新的一条。 */
  async selectLastCode(manager: EntityManager, clock: ZoneClock, mobile: string, scene: number | null): Promise<SmsCode | null> {
    const query = this.select(manager, Tables.SMS_CODE, CODE)
      .select(selectColumns(CODE, [...SMS_CODE_COLUMNS, 'create_time']))
      .andWhere(`${CODE}.mobile = :mobile`, { mobile });
    if (scene !== null) {
      query.andWhere(`${CODE}.scene = :scene`, { scene });
    }
    const rows = await query.orderBy(`${CODE}.id`, 'DESC').limit(1).getRawMany<Row>();
    const row = rows[0];
    return row === undefined ? null : toCode(row, clock);
  }

  insertCode(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.SMS_CODE, values);
  }

  /** 按「未使用」条件认领验证码，返回影响的行数。 */
  claimCode(
    manager: EntityManager,
    claim: { id: bigint; tenantId: bigint; mobile: string; scene: number },
    values: Record<string, unknown>,
  ): Promise<number> {
    const query = this.update(manager, Tables.SMS_CODE)
      .andWhere('id = :id', { id: sqlValue(claim.id) })
      .andWhere('used = 0')
      .andWhere('tenant_id = :tenantId', { tenantId: sqlValue(claim.tenantId) })
      .andWhere('mobile = :mobile', { mobile: claim.mobile })
      .andWhere('scene = :scene', { scene: claim.scene });
    return executeUpdate(query, values);
  }

  /**
   * 取同一手机号的签发锁（GET_LOCK，不等待）：1 取到返回 true，0 被其它会话持有返回 false。NULL 是服务端出错（内存不足、语句被
   * KILL 等），与其它意外的返回值一样按系统异常抛出，不当成被占用。manager 须绑定独占的会话（DbSession），锁随这个会话持有。
   */
  async tryLockMobile(manager: EntityManager, mobile: string): Promise<boolean> {
    if (isPostgres(manager)) {
      // 会话级 advisory 锁：锁按库隔离，pg 返回 boolean，不会是 NULL
      const pgRows = (await manager.query(`SELECT pg_try_advisory_lock(${smsSendLockKeyPg(manager.connection)}) AS locked`, [mobile])) as Row[];
      const pgLocked = pgRows[0]?.locked;
      if (typeof pgLocked === 'boolean') {
        return pgLocked;
      }
      throw new SystemError('获取短信签发锁失败：pg_try_advisory_lock 返回意外的结果');
    }
    if (isSqlServer(manager)) {
      // 应用锁按库隔离，随事务结束释放：0、1 为取到，-1 为被占用，其余是服务端出错
      const lockRows = (await manager.query(
        "DECLARE @result INT; EXEC @result = sp_getapplock @Resource = @0, @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 0; " +
          'SELECT @result AS locked',
        [`yudao:sms_code_send:${mobile}`],
      )) as Row[];
      const result = lockRows[0]?.locked;
      if (result === 0 || result === 1 || result === -1) {
        return result >= 0;
      }
      throw new SystemError(`获取短信签发锁失败：sp_getapplock 返回 ${String(result)}`);
    }
    const rows = (await manager.query(`SELECT GET_LOCK(${SMS_SEND_LOCK_NAME_SQL}, 0) AS locked`, [mobile])) as Row[];
    const locked = rows[0]?.locked;
    // mysql2 按列类型给出数字或（bigNumberStrings）数字文本
    const text = locked === null || locked === undefined ? null : String(locked);
    if (text === '1') {
      return true;
    }
    if (text === '0') {
      return false;
    }
    throw new SystemError(`获取短信签发锁失败：GET_LOCK 返回 ${text === null ? 'NULL' : '意外的结果'}`);
  }

  /** 服务端是否为 OceanBase（MySQL 协议）。TypeORM 记下的 driver.version 只有数字部分，这里另查。 */
  async isOceanBase(manager: EntityManager): Promise<boolean> {
    if (isPostgres(manager) || isSqlServer(manager)) {
      return false;
    }
    const rows = (await manager.query('SELECT VERSION() AS version')) as Row[];
    return String(rows[0]?.version).includes('OceanBase');
  }

  /**
   * 释放会话持有的全部命名锁（RELEASE_ALL_LOCKS），返回释放的个数；结果不是整数时返回 null。持锁会话只取过一次签发锁，恰好为 1
   * 才说明锁已释放、会话里没有残留（同一会话重复 GET_LOCK 会累加次数，RELEASE_LOCK 返回 1 不代表已放开）。
   */
  async releaseSessionLocks(manager: EntityManager): Promise<number | null> {
    if (isPostgres(manager)) {
      // 先数会话持有的 advisory 锁，再全部释放（pg_advisory_unlock_all 不返回个数）；同一会话重复取锁在 pg_locks 里仍是一行，
      // 持锁会话只取过一次，恰为 1 才说明锁已放开、会话里没有别的残留
      const held = (await manager.query(
        "SELECT COUNT(*) AS held FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted",
      )) as Row[];
      await manager.query('SELECT pg_advisory_unlock_all()');
      const count = String(held[0]?.held);
      return /^\d+$/.test(count) ? Number(count) : null;
    }
    const rows = (await manager.query('SELECT RELEASE_ALL_LOCKS() AS released')) as Row[];
    const text = String(rows[0]?.released);
    return /^\d+$/.test(text) ? Number(text) : null;
  }
}
