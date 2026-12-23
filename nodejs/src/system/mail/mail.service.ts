/**
 * 邮箱账号、邮件模板、邮件日志与发送（MailAccountServiceImpl、MailTemplateServiceImpl、MailLogServiceImpl、
 * MailSendServiceImpl），按 Go system/mail/service.go 移植。
 *
 * Java 按编号缓存账号（Redis mail_account）、按编码缓存模板（Redis mail_template），修改、删除时清理；这里每次查库，经接口的
 * 结果相同（nodejs/AGENTS.md 第 13 节）。
 *
 * 发送是异步的（Java MailProducer → MailSendConsumer）：请求只写 INIT 日志并返回编号，SMTP 投递与结果回写在后台执行。
 * 停机时先等 10 秒，仍未结束的发送随即取消（关闭 SMTP 连接，日志保持 INIT，与 Java 进程退出时一样），再最多等 1 秒。
 */
import { EventEmitter } from 'node:events';

import { Inject, Injectable, type OnApplicationShutdown } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import type { JavaValue } from '../../framework/common/util/json/json-value.js';
import { isBlank } from '../../framework/common/util/string/string.js';
import { getLogger } from '../../framework/config/logger.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { MailSendStatus } from '../enums/mail-send-status.js';
import { decodeParams, encodeParams, formatNotifyTemplateContent, parseTemplateContentParams } from '../notify/notify-params.js';
import { formatHtml } from './jsoup.js';
import { isHutoolEmail } from './mail-email.js';
import type { MailAccountSaveReqVO, MailTemplateSaveReqVO } from './mail.dto.js';
import {
  type MailAccount,
  type MailAccountPageQuery,
  type MailLog,
  type MailLogPageQuery,
  MailRepository,
  type MailTemplate,
  type MailTemplatePageQuery,
} from './mail.repository.js';
import { type SmtpAccount, type SmtpOptions, sendMail } from './smtp/smtp.js';

const logger = getLogger('mail');

/** 停机时等待进行中的后台发送的时限，到时取消仍在进行的发送。 */
const STOP_TIMEOUT_MS = 10_000;

/** 取消后台发送后，再等它们收尾的时间。 */
const STOP_GRACE_MS = 1_000;

/** SMTP 发送选项（测试时指定信任的根证书、本机名）。 */
export const MAIL_SMTP_OPTIONS = Symbol('MAIL_SMTP_OPTIONS');

/** 按用户编号与类型取邮箱（MailSendServiceImpl#getUserMail）。 */
export type UserMailLookup = (userId: bigint, userType: number) => Promise<string | null>;

/** 请求已通过 @NotNull 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`邮件请求的 ${field} 为 null`);
  }
  return value;
}

function bit(value: boolean): number {
  return value ? 1 : 0;
}

/**
 * MailTemplateServiceImpl#parseTemplateTitleAndContentParams：标题的参数名（可重复）在前，再接内容里标题没有的参数名
 * （内容内部同样去重）。
 */
export function parseTitleAndContentParams(title: string, content: string): string[] {
  const params = parseTemplateContentParams(title);
  for (const param of parseTemplateContentParams(content)) {
    if (!params.includes(param)) {
      params.push(param);
    }
  }
  return params;
}

/**
 * MailSendServiceImpl#validateTemplateParams：模板的每个参数名都要有非 null 的值；params 列为 NULL、templateParams 为 null
 * 而模板有参数时 Java 空指针，按系统异常。
 */
export function validateTemplateParams(template: MailTemplate, templateParams: JavaValue): void {
  const keys = decodeParams(template.params);
  if (keys === null) {
    throw new SystemError(`邮件模板 ${template.id} 的 params 为 null`);
  }
  for (const key of keys) {
    if (templateParams.isNull) {
      throw new SystemError(`邮件模板 ${template.code} 有参数，templateParams 为 null`);
    }
    if (key === null) {
      throw exception(ErrorCodes.MAIL_SEND_TEMPLATE_PARAM_MISS, 'null');
    }
    if (templateParams.get(key).isNull) {
      throw exception(ErrorCodes.MAIL_SEND_TEMPLATE_PARAM_MISS, key);
    }
  }
}

/** HTML 实体的反转义链（MailSendServiceImpl#formatMailTitle），依次替换。 */
const TITLE_ENTITIES: ReadonlyArray<readonly [string, string]> = [
  ['&amp;', '&'],
  ['&lt;', '<'],
  ['&gt;', '>'],
  ['&quot;', '"'],
  ['&#39;', "'"],
  ['&nbsp;', ' '],
];

/**
 * MailSendServiceImpl#formatMailTitle：替换参数后按 Java 的替换链反转义 HTML 实体（不解析 HTML）。依次替换（不是一次性
 * 替换）：`&amp;lt;` 先变成 `&lt;` 再变成 `<`。
 */
export function formatMailTitle(title: string, params: JavaValue): string {
  let formatted = formatNotifyTemplateContent(title, params);
  for (const [entity, text] of TITLE_ENTITIES) {
    formatted = formatted.split(entity).join(text);
  }
  return formatted;
}

/** LinkedHashSet<String>：保持首次出现的顺序，只收 Hutool Validator.isEmail 合法的地址。 */
export class MailSet {
  readonly list: string[] = [];

  add(mail: string | null): void {
    if (mail !== null && isHutoolEmail(mail) && !this.list.includes(mail)) {
      this.list.push(mail);
    }
  }

  addAll(mails: ReadonlyArray<string | null> | null): void {
    for (const mail of mails ?? []) {
      this.add(mail);
    }
  }
}

/**
 * MailSendServiceImpl#buildMailAccount 加上 Hutool 6.0.0-M22 MailAccount#defaultIfEmpty 的回退：用户名为 StrUtil.isBlank
 * 时用发件邮箱（Go 侧实跑：output/go/mail-smtp-probe 的 blank_user），主机为空白时用 `smtp.` 加发件邮箱 `@` 之后的部分。端口
 * -1 对 Angus Mail 表示没有指定（SMTPTransport#protocolConnect），用默认端口：25，开启 SSL 时 465。
 */
export function smtpAccountOf(account: MailAccount): SmtpAccount {
  return {
    host: isBlank(account.host) ? `smtp.${account.mail.slice(account.mail.indexOf('@') + 1)}` : account.host,
    port: account.port === -1 ? (account.sslEnable ? 465 : 25) : account.port,
    username: isBlank(account.username) ? account.mail : account.username,
    password: account.password,
    ssl: account.sslEnable,
    startTls: account.starttlsEnable,
    timeoutMillis: account.timeout,
  };
}

/** MailSendMessage：后台发送需要的内容。 */
interface Outgoing {
  readonly logId: bigint;
  readonly accountId: bigint;
  readonly nickname: string | null;
  readonly title: string;
  readonly content: string;
  readonly to: readonly string[];
  readonly cc: readonly string[];
  readonly bcc: readonly string[];
}

@Injectable()
export class MailService implements OnApplicationShutdown {
  private readonly events = new EventEmitter<{ mailSend: [operator: bigint | null, message: Outgoing] }>();
  private readonly sending = new Set<Promise<void>>();
  /** 停机时触发，正在进行的后台发送随之关闭连接。 */
  private readonly stopping = new AbortController();

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(MailRepository) private readonly repository: MailRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(MAIL_SMTP_OPTIONS) private readonly smtpOptions: SmtpOptions,
  ) {
    this.events.on('mailSend', (operator, message) => {
      this.runBackground(message.logId, (signal) => this.doSendMail(signal, operator, message));
    });
  }

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  // ========== 邮箱账号 ==========

  /** MailAccountServiceImpl#createMailAccount：请求里带 id 时照写（BeanUtils 同名复制）。 */
  async createMailAccount(operator: bigint | null, req: MailAccountSaveReqVO): Promise<bigint> {
    const values: Record<string, unknown> = { ...this.accountValues(req), ...insertAudit(this.now(), operator) };
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertAccount(this.manager, values));
  }

  /** MailAccountServiceImpl#updateMailAccount：id 为 null 时查不到，报账号不存在。 */
  async updateMailAccount(operator: bigint | null, req: MailAccountSaveReqVO): Promise<void> {
    const id = await this.validateMailAccountExists(req.id);
    await this.repository.updateAccount(this.manager, id, { ...this.accountValues(req), ...updateAudit(this.now(), operator) });
  }

  private accountValues(req: MailAccountSaveReqVO): Record<string, unknown> {
    return {
      mail: present(req.mail, 'mail'),
      username: present(req.username, 'username'),
      password: present(req.password, 'password'),
      host: present(req.host, 'host'),
      port: present(req.port, 'port'),
      ssl_enable: bit(present(req.sslEnable, 'sslEnable')),
      starttls_enable: bit(present(req.starttlsEnable, 'starttlsEnable')),
      timeout: present(req.timeout, 'timeout'),
    };
  }

  /** MailAccountServiceImpl#deleteMailAccount：先校验存在，再校验没有模板使用该账号。 */
  async deleteMailAccount(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateMailAccountExists(id);
    await this.validateAccountHasNoTemplate(id);
    await this.repository.deleteAccounts(this.manager, [id], updateAudit(this.now(), operator));
  }

  /** MailAccountServiceImpl#deleteMailAccountList：不校验存在，逐个校验没有模板使用，空集合不删。 */
  async deleteMailAccountList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    for (const id of ids) {
      await this.validateAccountHasNoTemplate(id);
    }
    await this.repository.deleteAccounts(this.manager, ids, updateAudit(this.now(), operator));
  }

  private async validateAccountHasNoTemplate(accountId: bigint): Promise<void> {
    if ((await this.repository.countTemplatesByAccount(this.manager, accountId)) > 0n) {
      throw exception(ErrorCodes.MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS);
    }
  }

  private async validateMailAccountExists(id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getMailAccount(id)) === null) {
      throw exception(ErrorCodes.MAIL_ACCOUNT_NOT_EXISTS);
    }
    return id;
  }

  getMailAccount(id: bigint): Promise<MailAccount | null> {
    return this.repository.selectAccount(this.manager, this.clock, id);
  }

  /** MailAccountServiceImpl#getMailAccountList（按主键顺序）。 */
  getMailAccountList(): Promise<MailAccount[]> {
    return this.repository.selectAccountList(this.manager, this.clock);
  }

  getMailAccountPage(req: MailAccountPageQuery): Promise<PageResult<MailAccount>> {
    return this.repository.selectAccountPage(this.manager, this.clock, req);
  }

  // ========== 邮件模板 ==========

  /** MailTemplateServiceImpl#createMailTemplate：编码唯一，不校验账号是否存在。 */
  async createMailTemplate(operator: bigint | null, req: MailTemplateSaveReqVO): Promise<bigint> {
    await this.validateCodeUnique(null, present(req.code, 'code'));
    const values: Record<string, unknown> = { ...this.templateValues(req), ...insertAudit(this.now(), operator) };
    setIfNotNull(values, 'nickname', req.nickname);
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertTemplate(this.manager, values));
  }

  /** MailTemplateServiceImpl#updateMailTemplate：校验存在 → 编码唯一；nickname、remark 为 null 时不写。 */
  async updateMailTemplate(operator: bigint | null, req: MailTemplateSaveReqVO): Promise<void> {
    if (req.id === null) {
      throw exception(ErrorCodes.MAIL_TEMPLATE_NOT_EXISTS);
    }
    await this.validateTemplateExists(req.id);
    await this.validateCodeUnique(req.id, present(req.code, 'code'));
    const values: Record<string, unknown> = { ...this.templateValues(req), ...updateAudit(this.now(), operator) };
    setIfNotNull(values, 'nickname', req.nickname);
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateTemplate(this.manager, req.id, values);
  }

  private templateValues(req: MailTemplateSaveReqVO): Record<string, unknown> {
    const title = present(req.title, 'title');
    const content = present(req.content, 'content');
    return {
      name: present(req.name, 'name'),
      code: present(req.code, 'code'),
      account_id: present(req.accountId, 'accountId'),
      title,
      content,
      params: encodeParams(parseTitleAndContentParams(title, content)),
      status: present(req.status, 'status'),
    };
  }

  /** MailTemplateServiceImpl#validateCodeUnique（selectByCode 为 selectOne，多行按系统异常）。 */
  private async validateCodeUnique(id: bigint | null, code: string): Promise<void> {
    const found = await this.repository.selectTemplateByCode(this.manager, this.clock, code);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.MAIL_TEMPLATE_CODE_EXISTS, code);
    }
  }

  async deleteMailTemplate(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateTemplateExists(id);
    await this.repository.deleteTemplates(this.manager, [id], updateAudit(this.now(), operator));
  }

  /** MailTemplateServiceImpl#deleteMailTemplateList：不校验存在，空集合不删。 */
  async deleteMailTemplateList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteTemplates(this.manager, ids, updateAudit(this.now(), operator));
  }

  private async validateTemplateExists(id: bigint): Promise<void> {
    if ((await this.getMailTemplate(id)) === null) {
      throw exception(ErrorCodes.MAIL_TEMPLATE_NOT_EXISTS);
    }
  }

  getMailTemplate(id: bigint): Promise<MailTemplate | null> {
    return this.repository.selectTemplate(this.manager, this.clock, id);
  }

  getMailTemplatePage(req: MailTemplatePageQuery): Promise<PageResult<MailTemplate>> {
    return this.repository.selectTemplatePage(this.manager, this.clock, req);
  }

  getMailTemplateListByStatus(status: number): Promise<MailTemplate[]> {
    return this.repository.selectTemplatesByStatus(this.manager, this.clock, status);
  }

  // ========== 邮件日志 ==========

  getMailLog(id: bigint): Promise<MailLog | null> {
    return this.repository.selectLog(this.manager, this.clock, id);
  }

  getMailLogPage(req: MailLogPageQuery): Promise<PageResult<MailLog>> {
    return this.repository.selectLogPage(this.manager, this.clock, req);
  }

  // ========== 发送 ==========

  /** MailSendService#sendSingleMailToAdmin。 */
  sendSingleMailToAdmin(
    operator: bigint | null,
    userId: bigint | null,
    lookup: UserMailLookup | null,
    toMails: ReadonlyArray<string | null> | null,
    ccMails: ReadonlyArray<string | null> | null,
    bccMails: ReadonlyArray<string | null> | null,
    templateCode: string,
    templateParams: JavaValue,
  ): Promise<bigint> {
    return this.sendSingleMail(operator, toMails, ccMails, bccMails, userId, UserType.ADMIN, lookup, templateCode, templateParams);
  }

  /**
   * MailSendServiceImpl#sendSingleMail：模板 → 账号 → 参数；用户自己的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool
   * Validator.isEmail 丢弃并去重；没有收件人时报 1_002_025_001。模板开启时写 INIT 日志并在后台发送，否则写 IGNORE 日志不
   * 发送。日志的 template_title 是模板原标题，正文是替换参数并经 Jsoup 处理后的 HTML。
   */
  async sendSingleMail(
    operator: bigint | null,
    toMails: ReadonlyArray<string | null> | null,
    ccMails: ReadonlyArray<string | null> | null,
    bccMails: ReadonlyArray<string | null> | null,
    userId: bigint | null,
    userType: number | null,
    lookup: UserMailLookup | null,
    templateCode: string,
    templateParams: JavaValue,
  ): Promise<bigint> {
    const template = await this.repository.selectTemplateByCode(this.manager, this.clock, templateCode);
    if (template === null) {
      throw exception(ErrorCodes.MAIL_TEMPLATE_NOT_EXISTS);
    }
    const account = await this.getMailAccount(template.accountId);
    if (account === null) {
      throw exception(ErrorCodes.MAIL_ACCOUNT_NOT_EXISTS);
    }
    validateTemplateParams(template, templateParams);
    const userMail = userId !== null && userType !== null && lookup !== null ? await lookup(userId, userType) : null;
    const to = new MailSet();
    to.add(userMail);
    to.addAll(toMails);
    const cc = new MailSet();
    cc.addAll(ccMails);
    const bcc = new MailSet();
    bcc.addAll(bccMails);
    if (to.list.length === 0) {
      throw exception(ErrorCodes.MAIL_SEND_MAIL_NOT_EXISTS);
    }
    const isSend = template.status === CommonStatus.ENABLE;
    const title = formatMailTitle(template.title, templateParams);
    const content = formatHtml(formatNotifyTemplateContent(template.content, templateParams));
    if (templateParams.isNull) {
      // NOT_NULL 字段策略下不写该列，由数据库报 template_params 没有默认值
      throw new SystemError('system_mail_log.template_params 不能为 null');
    }
    const values: Record<string, unknown> = {
      to_mails: to.list.join(','),
      cc_mails: cc.list.join(','),
      bcc_mails: bcc.list.join(','),
      account_id: account.id,
      from_mail: account.mail,
      template_id: template.id,
      template_code: template.code,
      template_title: template.title,
      template_content: content,
      template_params: templateParams.toJson(),
      send_status: isSend ? MailSendStatus.INIT : MailSendStatus.IGNORE,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'user_id', userId);
    setIfNotNull(values, 'user_type', userType);
    setIfNotNull(values, 'template_nickname', template.nickname);
    const logId = await this.repository.insertLog(this.manager, values);
    if (isSend) {
      const message: Outgoing = {
        logId,
        accountId: account.id,
        nickname: template.nickname,
        title,
        content,
        to: to.list,
        cc: cc.list,
        bcc: bcc.list,
      };
      this.events.emit('mailSend', operator, message);
    }
    return logId;
  }

  /**
   * 在后台执行一次发送：计入停机时等待的数量；不随请求结束取消，停机时取消；异常只记日志（Java 在 MQ 消费线程里，异常不影响
   * 服务），邮件日志保持当时的状态。
   */
  runBackground(logId: bigint, send: (signal: AbortSignal) => Promise<void>): void {
    const task = Promise.resolve()
      .then(() => send(this.stopping.signal))
      .catch((error: unknown) => {
        logger.error({ logId: logId.toString(), errorType: error instanceof Error ? error.name : typeof error }, '后台发送邮件异常');
      })
      .finally(() => {
        this.sending.delete(task);
      });
    this.sending.add(task);
  }

  /**
   * MailSendServiceImpl#doSendMail：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在 INIT）；发送成功写 SUCCESS 与
   * Message-ID，失败写 FAILURE 与固定格式的原因。停机取消的发送不写结果，日志保持 INIT。
   */
  private async doSendMail(signal: AbortSignal, operator: bigint | null, message: Outgoing): Promise<void> {
    let account: MailAccount | null;
    try {
      account = await this.getMailAccount(message.accountId);
    } catch (error) {
      logger.error({ logId: message.logId.toString(), errorType: error instanceof Error ? error.name : typeof error }, '发送邮件失败：读取邮箱账号失败');
      return;
    }
    if (account === null) {
      logger.error({ logId: message.logId.toString() }, '发送邮件失败：邮箱账号不存在');
      return;
    }
    let messageId: string | null = null;
    let sendError: unknown = null;
    try {
      messageId = await sendMail(signal, this.smtpOptions, smtpAccountOf(account), {
        fromName: message.nickname ?? '',
        from: account.mail,
        to: message.to,
        cc: message.cc,
        bcc: message.bcc,
        subject: message.title,
        html: message.content,
        date: new Date(),
      });
    } catch (error) {
      sendError = error;
    }
    if (sendError !== null && signal.aborted) {
      logger.warn({ logId: message.logId.toString() }, '停止服务，邮件发送中断，日志保持 INIT');
      return;
    }
    // 已经发出的邮件照常写结果，不随停机取消
    const now = this.now();
    const values: Record<string, unknown> = { send_time: now, ...updateAudit(now, operator) };
    if (sendError !== null) {
      logger.warn({ logId: message.logId.toString(), errorType: sendError instanceof Error ? sendError.name : typeof sendError }, '发送邮件失败');
      values.send_status = MailSendStatus.FAILURE;
      values.send_exception = sendError instanceof Error ? sendError.message : String(sendError);
    } else {
      values.send_status = MailSendStatus.SUCCESS;
      values.send_message_id = messageId;
    }
    await this.repository.updateLog(this.manager, message.logId, values);
  }

  /** 等待进行中的后台发送结束，最多 timeoutMs 毫秒；全部结束时为 true。 */
  async waitIdle(timeoutMs: number): Promise<boolean> {
    let timer: NodeJS.Timeout | undefined;
    const expired = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    const idle = (async (): Promise<boolean> => {
      while (this.sending.size > 0) {
        await Promise.allSettled([...this.sending]);
      }
      return true;
    })();
    try {
      return await Promise.race([idle, expired]);
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * 停止服务时等待进行中的后台发送：超过 timeoutMs 时取消仍在进行的发送（关闭 SMTP 连接，日志保持 INIT），再最多等 1 秒，
   * 返回 false。
   */
  async stop(timeoutMs: number): Promise<boolean> {
    if (await this.waitIdle(timeoutMs)) {
      return true;
    }
    this.stopping.abort();
    await this.waitIdle(STOP_GRACE_MS);
    return false;
  }

  /** HTTP 排空后（不再有新的发送）等待进行中的后台发送。 */
  async onApplicationShutdown(): Promise<void> {
    if (this.sending.size === 0) {
      return;
    }
    const finished = await this.stop(STOP_TIMEOUT_MS);
    logger.info({ finished }, '邮件的后台发送已停止等待');
  }
}
