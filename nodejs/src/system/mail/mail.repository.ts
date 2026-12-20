/**
 * 邮箱账号、邮件模板、邮件日志的表访问（MailAccountMapper、MailTemplateMapper、MailLogMapper）。三个 DO 都标注
 * @TenantIgnore（表里没有 tenant_id 列）：查询与写入不带租户条件。
 */
import { Injectable } from '@nestjs/common';
import type { EntityManager, ObjectLiteral, SelectQueryBuilder, UpdateQueryBuilder } from 'typeorm';

import {
  bitToBoolean,
  executeUpdate,
  insertRow,
  markDeleted,
  notDeleted,
  sqlValue,
  toBigInt,
  toBigIntOrNull,
  toInt,
  toStringOrNull,
} from '../../framework/db/columns.js';
import { findInSet } from '../../framework/db/dialect.js';
import { betweenIfPresent, eqIfPresent, likeIfPresent, selectCount, selectPage, whereIn } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import type { ZoneClock } from '../../framework/db/zone-clock.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { applyTenant, TenantScope } from '../../framework/tenant/tenant-scope.js';
import type { TimeRange } from '../../framework/web/binding/request-params.js';
import type { PageParam } from '../../framework/common/pojo/page-param.js';
import { selectColumns, Tables } from '../entity/tables.js';

type Row = Record<string, unknown>;

/** 三个邮件 DO 的 @TenantIgnore。 */
export const MAIL_SCOPE = TenantScope.ignore('邮箱账号、邮件模板、邮件日志的 DO 都标注 @TenantIgnore');

export const MAIL_ACCOUNT_COLUMNS = ['id', 'mail', 'username', 'password', 'host', 'port', 'ssl_enable', 'starttls_enable', 'timeout'];
export const MAIL_TEMPLATE_COLUMNS = ['id', 'name', 'code', 'account_id', 'nickname', 'title', 'content', 'params', 'status', 'remark'];
export const MAIL_LOG_COLUMNS = [
  'id',
  'user_id',
  'user_type',
  'to_mails',
  'cc_mails',
  'bcc_mails',
  'account_id',
  'from_mail',
  'template_id',
  'template_code',
  'template_nickname',
  'template_title',
  'template_content',
  'template_params',
  'send_status',
  'send_time',
  'send_message_id',
  'send_exception',
];

/** MailAccountDO（密码明文存储，没有加密类型处理器）。 */
export interface MailAccount {
  id: bigint;
  mail: string;
  username: string;
  password: string;
  host: string;
  port: number;
  sslEnable: boolean;
  starttlsEnable: boolean;
  timeout: number;
  createTime: Date;
}

/** MailTemplateDO。params 是库里的 JSON 文本（`List<String>`）。 */
export interface MailTemplate {
  id: bigint;
  name: string;
  code: string;
  accountId: bigint;
  nickname: string | null;
  title: string;
  content: string;
  params: string | null;
  status: number;
  remark: string | null;
  createTime: Date;
}

/** MailLogDO。三个收件人列是 StringListTypeHandler 的逗号连接文本，templateParams 是库里的 JSON 文本。 */
export interface MailLog {
  id: bigint;
  userId: bigint | null;
  userType: number | null;
  toMails: string | null;
  ccMails: string | null;
  bccMails: string | null;
  accountId: bigint;
  fromMail: string;
  templateId: bigint;
  templateCode: string;
  templateNickname: string | null;
  templateTitle: string;
  templateContent: string;
  templateParams: string | null;
  sendStatus: number;
  sendTime: Date | null;
  sendMessageId: string | null;
  sendException: string | null;
  createTime: Date;
}

function toAccount(row: Row, clock: ZoneClock): MailAccount {
  return {
    id: toBigInt(row.id),
    mail: String(row.mail),
    username: String(row.username),
    password: String(row.password),
    host: String(row.host),
    port: toInt(row.port),
    sslEnable: bitToBoolean(row.ssl_enable),
    starttlsEnable: bitToBoolean(row.starttls_enable),
    timeout: toInt(row.timeout),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toTemplate(row: Row, clock: ZoneClock): MailTemplate {
  return {
    id: toBigInt(row.id),
    name: String(row.name),
    code: String(row.code),
    accountId: toBigInt(row.account_id),
    nickname: toStringOrNull(row.nickname),
    title: String(row.title),
    content: String(row.content),
    params: toStringOrNull(row.params),
    status: toInt(row.status),
    remark: toStringOrNull(row.remark),
    createTime: clock.parse(String(row.create_time)),
  };
}

function toLog(row: Row, clock: ZoneClock): MailLog {
  return {
    id: toBigInt(row.id),
    userId: toBigIntOrNull(row.user_id),
    userType: row.user_type === null || row.user_type === undefined ? null : toInt(row.user_type),
    toMails: toStringOrNull(row.to_mails),
    ccMails: toStringOrNull(row.cc_mails),
    bccMails: toStringOrNull(row.bcc_mails),
    accountId: toBigInt(row.account_id),
    fromMail: String(row.from_mail),
    templateId: toBigInt(row.template_id),
    templateCode: String(row.template_code),
    templateNickname: toStringOrNull(row.template_nickname),
    templateTitle: String(row.template_title),
    templateContent: String(row.template_content),
    templateParams: toStringOrNull(row.template_params),
    sendStatus: toInt(row.send_status),
    sendTime: row.send_time === null || row.send_time === undefined ? null : clock.parse(String(row.send_time)),
    sendMessageId: toStringOrNull(row.send_message_id),
    sendException: toStringOrNull(row.send_exception),
    createTime: clock.parse(String(row.create_time)),
  };
}

/** MailAccountPageReqVO。 */
export interface MailAccountPageQuery {
  page: PageParam;
  mail: string | null;
  username: string | null;
}

/** MailTemplatePageReqVO。 */
export interface MailTemplatePageQuery {
  page: PageParam;
  status: number | null;
  code: string | null;
  name: string | null;
  accountId: bigint | null;
  createTime: TimeRange;
}

/** MailLogPageReqVO。 */
export interface MailLogPageQuery {
  page: PageParam;
  userId: bigint | null;
  userType: number | null;
  toMail: string | null;
  accountId: bigint | null;
  templateId: bigint | null;
  sendStatus: number | null;
  sendTime: TimeRange;
}

const ACCOUNT = 'a';
const TEMPLATE = 't';
const LOG = 'l';

@Injectable()
export class MailRepository {
  private select(manager: EntityManager, table: string, alias: string): SelectQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().from(table, alias), MAIL_SCOPE, alias), alias);
  }

  private update(manager: EntityManager, table: string): UpdateQueryBuilder<ObjectLiteral> {
    return notDeleted(applyTenant(manager.createQueryBuilder().update(table), MAIL_SCOPE));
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
    return markDeleted(whereIn(applyTenant(manager.createQueryBuilder().update(table), MAIL_SCOPE), 'id', ids), audit);
  }

  // ========== 邮箱账号 ==========

  selectAccount(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<MailAccount | null> {
    return this.byId(manager, Tables.MAIL_ACCOUNT, ACCOUNT, MAIL_ACCOUNT_COLUMNS, id, (row) => toAccount(row, clock));
  }

  /** MailAccountMapper#selectList：全部账号，按编号排序。 */
  async selectAccountList(manager: EntityManager, clock: ZoneClock): Promise<MailAccount[]> {
    const rows = await this.select(manager, Tables.MAIL_ACCOUNT, ACCOUNT)
      .select(selectColumns(ACCOUNT, [...MAIL_ACCOUNT_COLUMNS, 'create_time']))
      .orderBy(`${ACCOUNT}.id`, 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toAccount(row, clock));
  }

  /** MailAccountMapper#selectPage：mail、username 模糊，按 id 倒序。 */
  selectAccountPage(manager: EntityManager, clock: ZoneClock, req: MailAccountPageQuery): Promise<PageResult<MailAccount>> {
    return selectPage(
      () => {
        const query = likeIfPresent(this.select(manager, Tables.MAIL_ACCOUNT, ACCOUNT), `${ACCOUNT}.mail`, req.mail);
        return likeIfPresent(query, `${ACCOUNT}.username`, req.username);
      },
      selectColumns(ACCOUNT, [...MAIL_ACCOUNT_COLUMNS, 'create_time']),
      [[`${ACCOUNT}.id`, 'DESC']],
      req.page,
      (row) => toAccount(row, clock),
    );
  }

  insertAccount(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.MAIL_ACCOUNT, values);
  }

  updateAccount(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, Tables.MAIL_ACCOUNT).andWhere('id = :id', { id: sqlValue(id) }), values);
  }

  deleteAccounts(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return this.markDeletedByIds(manager, Tables.MAIL_ACCOUNT, ids, audit);
  }

  // ========== 邮件模板 ==========

  selectTemplate(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<MailTemplate | null> {
    return this.byId(manager, Tables.MAIL_TEMPLATE, TEMPLATE, MAIL_TEMPLATE_COLUMNS, id, (row) => toTemplate(row, clock));
  }

  /** MailTemplateMapper#selectByCode（selectOne：多于一行时按系统异常）。 */
  async selectTemplateByCode(manager: EntityManager, clock: ZoneClock, code: string): Promise<MailTemplate | null> {
    const rows = await this.select(manager, Tables.MAIL_TEMPLATE, TEMPLATE)
      .select(selectColumns(TEMPLATE, [...MAIL_TEMPLATE_COLUMNS, 'create_time']))
      .andWhere(`${TEMPLATE}.code = :code`, { code })
      .orderBy(`${TEMPLATE}.id`, 'ASC')
      .limit(2)
      .getRawMany<Row>();
    if (rows.length > 1) {
      throw new SystemError(`邮件模板编码 ${JSON.stringify(code)} 有多行（selectOne 返回多行）`);
    }
    const row = rows[0];
    return row === undefined ? null : toTemplate(row, clock);
  }

  /** MailTemplateMapper#selectCountByAccountId。 */
  countTemplatesByAccount(manager: EntityManager, accountId: bigint): Promise<bigint> {
    return selectCount(
      this.select(manager, Tables.MAIL_TEMPLATE, TEMPLATE).andWhere(`${TEMPLATE}.account_id = :accountId`, { accountId: sqlValue(accountId) }),
    );
  }

  /** MailTemplateMapper#selectPage：status 相等，code、name 模糊，accountId 相等，创建时间区间，按 id 倒序。 */
  selectTemplatePage(manager: EntityManager, clock: ZoneClock, req: MailTemplatePageQuery): Promise<PageResult<MailTemplate>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, Tables.MAIL_TEMPLATE, TEMPLATE), `${TEMPLATE}.status`, req.status);
        likeIfPresent(query, `${TEMPLATE}.code`, req.code);
        likeIfPresent(query, `${TEMPLATE}.name`, req.name);
        eqIfPresent(query, `${TEMPLATE}.account_id`, req.accountId);
        return betweenIfPresent(query, `${TEMPLATE}.create_time`, req.createTime);
      },
      selectColumns(TEMPLATE, [...MAIL_TEMPLATE_COLUMNS, 'create_time']),
      [[`${TEMPLATE}.id`, 'DESC']],
      req.page,
      (row) => toTemplate(row, clock),
    );
  }

  /** MailTemplateMapper#selectListByStatus（主键顺序）。 */
  async selectTemplatesByStatus(manager: EntityManager, clock: ZoneClock, status: number): Promise<MailTemplate[]> {
    const rows = await this.select(manager, Tables.MAIL_TEMPLATE, TEMPLATE)
      .select(selectColumns(TEMPLATE, [...MAIL_TEMPLATE_COLUMNS, 'create_time']))
      .andWhere(`${TEMPLATE}.status = :status`, { status })
      .orderBy(`${TEMPLATE}.id`, 'ASC')
      .getRawMany<Row>();
    return rows.map((row) => toTemplate(row, clock));
  }

  insertTemplate(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.MAIL_TEMPLATE, values);
  }

  updateTemplate(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, Tables.MAIL_TEMPLATE).andWhere('id = :id', { id: sqlValue(id) }), values);
  }

  deleteTemplates(manager: EntityManager, ids: readonly bigint[], audit: Record<string, string | null>): Promise<number> {
    return this.markDeletedByIds(manager, Tables.MAIL_TEMPLATE, ids, audit);
  }

  // ========== 邮件日志 ==========

  selectLog(manager: EntityManager, clock: ZoneClock, id: bigint): Promise<MailLog | null> {
    return this.byId(manager, Tables.MAIL_LOG, LOG, MAIL_LOG_COLUMNS, id, (row) => toLog(row, clock));
  }

  /**
   * MailLogMapper#selectPage：toMail 按 Hutool StrUtil.isNotBlank（NBSP、U+3000、U+FEFF 等也算空白）非空白时按
   * MyBatisUtils.findInSet 精确匹配（值不去空白）。
   */
  selectLogPage(manager: EntityManager, clock: ZoneClock, req: MailLogPageQuery): Promise<PageResult<MailLog>> {
    return selectPage(
      () => {
        const query = eqIfPresent(this.select(manager, Tables.MAIL_LOG, LOG), `${LOG}.user_id`, req.userId);
        eqIfPresent(query, `${LOG}.user_type`, req.userType);
        eqIfPresent(query, `${LOG}.account_id`, req.accountId);
        eqIfPresent(query, `${LOG}.template_id`, req.templateId);
        eqIfPresent(query, `${LOG}.send_status`, req.sendStatus);
        betweenIfPresent(query, `${LOG}.send_time`, req.sendTime);
        if (req.toMail !== null && !isBlank(req.toMail)) {
          query.andWhere(findInSet(manager, 'toMail', `${LOG}.to_mails`), { toMail: req.toMail });
        }
        return query;
      },
      selectColumns(LOG, [...MAIL_LOG_COLUMNS, 'create_time']),
      [[`${LOG}.id`, 'DESC']],
      req.page,
      (row) => toLog(row, clock),
    );
  }

  insertLog(manager: EntityManager, values: Record<string, unknown>): Promise<bigint> {
    return insertRow(manager, Tables.MAIL_LOG, values);
  }

  updateLog(manager: EntityManager, id: bigint, values: Record<string, unknown>): Promise<number> {
    return executeUpdate(this.update(manager, Tables.MAIL_LOG).andWhere('id = :id', { id: sqlValue(id) }), values);
  }
}
