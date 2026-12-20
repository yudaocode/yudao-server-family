/**
 * 短信渠道、模板、日志、发送与回调（SmsChannelServiceImpl、SmsTemplateServiceImpl、SmsLogServiceImpl、
 * SmsSendServiceImpl），按 Go system/sms 的 service.go、send.go 移植。
 *
 * Java 的 SmsClientFactory 按渠道编号缓存客户端（配置变化时刷新），模板按编码缓存在 Redis（sms_template，修改、删除时
 * 清空）；这里每次查库并新建客户端，经接口的读写结果相同（nodejs/AGENTS.md 第 13 节）。
 *
 * 发送是异步的（Java SmsProducer → SmsSendConsumer）：请求只写 INIT 日志并返回编号，渠道请求与结果回写在后台执行，
 * 每条最多 2 分钟；停机时最多等 10 秒让进行中的发送写完结果。
 */
import { Inject, Injectable, type OnApplicationShutdown } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, insertedId, putRequestedId, setIfNotNull, updateAudit } from '../../framework/db/columns.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { exception, SystemError } from '../../framework/common/exception/service-exception.js';
import { JavaValue } from '../../framework/common/util/json/json-value.js';
import { getLogger } from '../../framework/config/logger.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { CommonStatus } from '../../framework/common/enums/common-status.js';
import { ErrorCodes } from '../enums/error-code.js';
import { SmsReceiveStatus } from '../enums/sms-receive-status.js';
import { SmsSendStatus } from '../enums/sms-send-status.js';
import { decodeParams, encodeParams, formatNotifyTemplateContent, parseTemplateContentParams } from '../notify/notify-params.js';
import { type KeyValue, zoneWallClock } from './hutool.js';
import { rootCauseMessage, type SmsChannelProperties, type SmsClient, type SmsClientOptions, type SmsReceiveResult } from './client/sms-client.js';
import { createSmsClient } from './client/sms-client-factory.js';
import { SmsTemplateAuditStatus } from '../enums/sms-template-audit-status.js';
import type { SmsChannelSaveReqVO, SmsTemplateSaveReqVO } from './sms.dto.js';
import {
  type SmsChannel,
  type SmsChannelPageQuery,
  type SmsLog,
  type SmsLogPageQuery,
  SmsRepository,
  type SmsTemplate,
  type SmsTemplatePageQuery,
} from './sms.repository.js';

const logger = getLogger('sms');

/** 短信日志里遮蔽后的验证码（日志的正文与参数只存它，渠道收到原值）。 */
export const MASKED_VALUE = '******';

/** 认证验证码模板的参数名（SmsCodeServiceImpl#sendSmsCode 的 "code"）。 */
export const CODE_PARAM = 'code';

/** 后台发送一条短信（含渠道请求与回写日志）的上限。 */
const SEND_TIMEOUT_MS = 2 * 60_000;

/** 停机时等待进行中的后台发送的时限。 */
const STOP_TIMEOUT_MS = 10_000;

/** 渠道客户端的选项（测试时可替换传输与地址）。 */
export const SMS_CLIENT_OPTIONS = Symbol('SMS_CLIENT_OPTIONS');

/** 请求已通过 @NotNull 校验，字段不会是 null；走到这里为 null 是装配错误。 */
function present<T>(value: T | null, field: string): T {
  if (value === null) {
    throw new SystemError(`短信请求的 ${field} 为 null`);
  }
  return value;
}

/** SmsChannelServiceImpl#getSmsClient：BeanUtils 把渠道复制成 SmsChannelProperties。 */
export function propertiesOf(channel: SmsChannel): SmsChannelProperties {
  return {
    id: channel.id,
    signature: channel.signature,
    code: channel.code,
    apiKey: channel.apiKey,
    apiSecret: channel.apiSecret,
    callbackUrl: channel.callbackUrl,
  };
}

/**
 * SmsSendServiceImpl#buildTemplateParams：按模板的参数名顺序（可重复）取值，值为 null 时报缺失。params 列为 NULL、
 * templateParams 为 null 而模板有参数时 Java 空指针，按系统异常。
 */
export function buildTemplateParams(template: SmsTemplate, templateParams: JavaValue): KeyValue[] {
  const keys = decodeParams(template.params);
  if (keys === null) {
    throw new SystemError(`短信模板 ${template.id} 的 params 为 null`);
  }
  const params: KeyValue[] = [];
  for (const key of keys) {
    if (templateParams.isNull) {
      throw new SystemError(`短信模板 ${template.code} 有参数，templateParams 为 null`);
    }
    if (key === null) {
      throw exception(ErrorCodes.SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, 'null');
    }
    const value = templateParams.get(key);
    if (value.isNull) {
      throw exception(ErrorCodes.SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, key);
    }
    params.push({ key, value });
  }
  return params;
}

@Injectable()
export class SmsService implements OnApplicationShutdown {
  private readonly sending = new Set<Promise<void>>();
  private readonly options: SmsClientOptions;

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(SmsRepository) private readonly repository: SmsRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(SMS_CLIENT_OPTIONS) options: Partial<SmsClientOptions>,
  ) {
    this.options = { ...options, wallClock: options.wallClock ?? zoneWallClock(clock) };
  }

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  private now(): string {
    return this.clock.format(new Date());
  }

  // ========== 短信渠道 ==========

  /** SmsChannelServiceImpl#createSmsChannel：请求里带 id 时照写（BeanUtils 同名复制）。 */
  async createSmsChannel(operator: bigint | null, req: SmsChannelSaveReqVO): Promise<bigint> {
    const values: Record<string, unknown> = {
      signature: present(req.signature, 'signature'),
      code: present(req.code, 'code'),
      status: present(req.status, 'status'),
      api_key: present(req.apiKey, 'apiKey'),
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    setIfNotNull(values, 'api_secret', req.apiSecret);
    setIfNotNull(values, 'callback_url', req.callbackUrl);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertChannel(this.manager, values));
  }

  /** SmsChannelServiceImpl#updateSmsChannel：id 为 null 时查不到，报渠道不存在；null 字段不写。 */
  async updateSmsChannel(operator: bigint | null, req: SmsChannelSaveReqVO): Promise<void> {
    const id = await this.validateSmsChannelExists(req.id);
    const values: Record<string, unknown> = {
      signature: present(req.signature, 'signature'),
      code: present(req.code, 'code'),
      status: present(req.status, 'status'),
      api_key: present(req.apiKey, 'apiKey'),
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    setIfNotNull(values, 'api_secret', req.apiSecret);
    setIfNotNull(values, 'callback_url', req.callbackUrl);
    await this.repository.updateChannel(this.manager, id, values);
  }

  /** SmsChannelServiceImpl#deleteSmsChannel：先校验存在，再校验没有模板使用该渠道。 */
  async deleteSmsChannel(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateSmsChannelExists(id);
    await this.validateChannelHasNoTemplate(id);
    await this.repository.deleteChannels(this.manager, [id], updateAudit(this.now(), operator));
  }

  /** SmsChannelServiceImpl#deleteSmsChannelList：不校验存在，逐个校验没有模板使用，再批量删除；空集合不删。 */
  async deleteSmsChannelList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    for (const id of ids) {
      await this.validateChannelHasNoTemplate(id);
    }
    await this.repository.deleteChannels(this.manager, ids, updateAudit(this.now(), operator));
  }

  private async validateChannelHasNoTemplate(channelId: bigint): Promise<void> {
    if ((await this.repository.countTemplatesByChannel(this.manager, channelId)) > 0n) {
      throw exception(ErrorCodes.SMS_CHANNEL_HAS_CHILDREN);
    }
  }

  private async validateSmsChannelExists(id: bigint | null): Promise<bigint> {
    if (id === null || (await this.getSmsChannel(id)) === null) {
      throw exception(ErrorCodes.SMS_CHANNEL_NOT_EXISTS);
    }
    return id;
  }

  getSmsChannel(id: bigint): Promise<SmsChannel | null> {
    return this.repository.selectChannel(this.manager, this.clock, id);
  }

  /** SmsChannelController#getSimpleSmsChannelList：全部渠道（含关闭的），按编号排序。 */
  getSmsChannelList(): Promise<SmsChannel[]> {
    return this.repository.selectChannelList(this.manager, this.clock);
  }

  getSmsChannelPage(req: SmsChannelPageQuery): Promise<PageResult<SmsChannel>> {
    return this.repository.selectChannelPage(this.manager, this.clock, req);
  }

  /** SmsChannelServiceImpl#getSmsClient(id)：渠道不存在时 Java 空指针，按系统异常。 */
  private async clientOfChannel(channelId: bigint): Promise<SmsClient> {
    const channel = await this.getSmsChannel(channelId);
    if (channel === null) {
      throw new SystemError(`短信渠道 ${channelId} 不存在，无法创建客户端`);
    }
    return createSmsClient(propertiesOf(channel), this.options);
  }

  /** SmsClientFactoryImpl 构造时按渠道编码建的客户端（apiKey「default default」、apiSecret「default」），只用来解析回调。 */
  private clientOfCode(code: string): SmsClient {
    return createSmsClient(
      { id: 0n, signature: null, code, apiKey: 'default default', apiSecret: 'default', callbackUrl: null },
      this.options,
    );
  }

  // ========== 短信模板 ==========

  /** SmsTemplateServiceImpl#createSmsTemplate：校验渠道 → 编码唯一 → 渠道侧模板；参数名从内容解析，渠道编码取自渠道。 */
  async createSmsTemplate(operator: bigint | null, req: SmsTemplateSaveReqVO): Promise<bigint> {
    const channelId = present(req.channelId, 'channelId');
    const channel = await this.validateTemplateChannel(channelId);
    await this.validateTemplateCodeDuplicate(null, present(req.code, 'code'));
    await this.validateApiTemplate(channelId, present(req.apiTemplateId, 'apiTemplateId'));
    const values: Record<string, unknown> = {
      type: present(req.type, 'type'),
      status: present(req.status, 'status'),
      code: req.code,
      name: present(req.name, 'name'),
      content: present(req.content, 'content'),
      params: encodeParams(parseTemplateContentParams(present(req.content, 'content'))),
      api_template_id: req.apiTemplateId,
      channel_id: channelId,
      channel_code: channel.code,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    putRequestedId(values, req.id);
    return insertedId(req.id, await this.repository.insertTemplate(this.manager, values));
  }

  /** SmsTemplateServiceImpl#updateSmsTemplate：校验存在 → 渠道 → 编码唯一 → 渠道侧模板；remark 为 null 时不写。 */
  async updateSmsTemplate(operator: bigint | null, req: SmsTemplateSaveReqVO): Promise<void> {
    if (req.id === null) {
      throw exception(ErrorCodes.SMS_TEMPLATE_NOT_EXISTS);
    }
    await this.validateTemplateExists(req.id);
    const channelId = present(req.channelId, 'channelId');
    const channel = await this.validateTemplateChannel(channelId);
    await this.validateTemplateCodeDuplicate(req.id, present(req.code, 'code'));
    await this.validateApiTemplate(channelId, present(req.apiTemplateId, 'apiTemplateId'));
    const values: Record<string, unknown> = {
      type: present(req.type, 'type'),
      status: present(req.status, 'status'),
      code: req.code,
      name: present(req.name, 'name'),
      content: present(req.content, 'content'),
      params: encodeParams(parseTemplateContentParams(present(req.content, 'content'))),
      api_template_id: req.apiTemplateId,
      channel_id: channelId,
      channel_code: channel.code,
      ...updateAudit(this.now(), operator),
    };
    setIfNotNull(values, 'remark', req.remark);
    await this.repository.updateTemplate(this.manager, req.id, values);
  }

  async deleteSmsTemplate(operator: bigint | null, id: bigint): Promise<void> {
    await this.validateTemplateExists(id);
    await this.repository.deleteTemplates(this.manager, [id], updateAudit(this.now(), operator));
  }

  /** SmsTemplateServiceImpl#deleteSmsTemplateList：不校验存在，空集合不删。 */
  async deleteSmsTemplateList(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    await this.repository.deleteTemplates(this.manager, ids, updateAudit(this.now(), operator));
  }

  private async validateTemplateExists(id: bigint): Promise<void> {
    if ((await this.getSmsTemplate(id)) === null) {
      throw exception(ErrorCodes.SMS_TEMPLATE_NOT_EXISTS);
    }
  }

  getSmsTemplate(id: bigint): Promise<SmsTemplate | null> {
    return this.repository.selectTemplate(this.manager, this.clock, id);
  }

  getSmsTemplatePage(req: SmsTemplatePageQuery): Promise<PageResult<SmsTemplate>> {
    return this.repository.selectTemplatePage(this.manager, this.clock, req);
  }

  getSmsTemplateListByStatus(status: number): Promise<SmsTemplate[]> {
    return this.repository.selectTemplatesByStatus(this.manager, this.clock, status);
  }

  /** SmsTemplateServiceImpl#validateSmsChannel：渠道不存在、或状态为关闭（1）时报错。 */
  private async validateTemplateChannel(channelId: bigint): Promise<SmsChannel> {
    const channel = await this.getSmsChannel(channelId);
    if (channel === null) {
      throw exception(ErrorCodes.SMS_CHANNEL_NOT_EXISTS);
    }
    if (channel.status === CommonStatus.DISABLE) {
      throw exception(ErrorCodes.SMS_CHANNEL_DISABLE);
    }
    return channel;
  }

  /** SmsTemplateServiceImpl#validateSmsTemplateCodeDuplicate（selectByCode 为 selectOne，多行按系统异常，同 Go）。 */
  private async validateTemplateCodeDuplicate(id: bigint | null, code: string): Promise<void> {
    const found = await this.repository.selectTemplateByCode(this.manager, this.clock, code);
    if (found !== null && (id === null || found.id !== id)) {
      throw exception(ErrorCodes.SMS_TEMPLATE_CODE_DUPLICATE, code);
    }
  }

  /**
   * SmsTemplateServiceImpl#validateApiTemplate：建客户端失败（渠道配置不合法）按系统异常；查询渠道侧模板失败报
   * 1_002_012_002（原因取 ExceptionUtil.getRootCauseMessage）；查不到、审核中、不通过分别报错，其它审核状态按系统异常
   * （Assert.equals）。
   */
  private async validateApiTemplate(channelId: bigint, apiTemplateId: string): Promise<void> {
    const client = await this.clientOfChannel(channelId);
    let template;
    try {
      template = await client.getSmsTemplate(apiTemplateId);
    } catch (error) {
      throw exception(ErrorCodes.SMS_TEMPLATE_API_ERROR, rootCauseMessage(error));
    }
    if (template === null) {
      throw exception(ErrorCodes.SMS_TEMPLATE_API_NOT_FOUND);
    }
    if (template.auditStatus === SmsTemplateAuditStatus.CHECKING) {
      throw exception(ErrorCodes.SMS_TEMPLATE_API_AUDIT_CHECKING);
    }
    if (template.auditStatus === SmsTemplateAuditStatus.FAIL) {
      throw exception(ErrorCodes.SMS_TEMPLATE_API_AUDIT_FAIL, template.auditReason ?? 'null');
    }
    if (template.auditStatus !== SmsTemplateAuditStatus.SUCCESS) {
      throw new SystemError(`短信模板(${apiTemplateId}) 审核状态(${String(template.auditStatus)}) 不正确`);
    }
  }

  // ========== 发送 ==========

  /** SmsSendServiceImpl#sendSingleSmsToAdmin：管理端测试发送，userId 为 null（请求的手机号已校验不为 null）。 */
  sendSingleSmsToAdmin(operator: bigint | null, mobile: string, templateCode: string, templateParams: JavaValue): Promise<bigint> {
    return this.sendSingleSms(operator, mobile, null, UserType.ADMIN, templateCode, templateParams, null);
  }

  /**
   * SmsSendServiceImpl#sendSingleSms：校验模板 → 渠道 → 手机号 → 模板参数；模板与渠道都开启时写 INIT 日志并在后台发送，
   * 否则写 IGNORE 日志、不发送。maskKey 不为 null 时日志的正文与参数把该参数换成 {@link MASKED_VALUE}（认证验证码），渠道
   * 照常收到原值；Java 原样记录。日志的渠道编码取实际发送的渠道（Java 取模板上冗余的渠道编码，渠道改编码后两者不同）。
   */
  async sendSingleSms(
    operator: bigint | null,
    mobile: string,
    userId: bigint | null,
    userType: number | null,
    templateCode: string,
    templateParams: JavaValue,
    maskKey: string | null,
  ): Promise<bigint> {
    const template = await this.repository.selectTemplateByCode(this.manager, this.clock, templateCode);
    if (template === null) {
      throw exception(ErrorCodes.SMS_SEND_TEMPLATE_NOT_EXISTS);
    }
    const channel = await this.getSmsChannel(template.channelId);
    if (channel === null) {
      throw exception(ErrorCodes.SMS_CHANNEL_NOT_EXISTS);
    }
    if (mobile === '') {
      throw exception(ErrorCodes.SMS_SEND_MOBILE_NOT_EXISTS);
    }
    const params = buildTemplateParams(template, templateParams);
    const isSend = template.status === CommonStatus.ENABLE && channel.status === CommonStatus.ENABLE;
    const logParams = maskKey === null ? templateParams : templateParams.with(maskKey, JavaValue.string(MASKED_VALUE));
    if (logParams.isNull) {
      // NOT_NULL 字段策略下不写该列，由数据库报 template_params 没有默认值
      throw new SystemError('system_sms_log.template_params 不能为 null');
    }
    const values: Record<string, unknown> = {
      channel_id: template.channelId,
      channel_code: channel.code,
      template_id: template.id,
      template_code: template.code,
      template_type: template.type,
      template_content: formatNotifyTemplateContent(template.content, logParams),
      template_params: logParams.toJson(),
      api_template_id: template.apiTemplateId,
      mobile,
      send_status: isSend ? SmsSendStatus.INIT : SmsSendStatus.IGNORE,
      receive_status: SmsReceiveStatus.INIT,
      ...insertAudit(this.now(), operator),
    };
    setIfNotNull(values, 'user_id', userId);
    setIfNotNull(values, 'user_type', userType);
    const logId = await this.repository.insertLog(this.manager, values);
    if (isSend) {
      this.runBackground(logId, () => this.doSendSms(logId, mobile, template.channelId, template.apiTemplateId, params));
    }
    return logId;
  }

  /** 在后台执行一次发送，计入进行中的发送（停机时等待）；超过 2 分钟不再等它（渠道请求自身另有 30 秒上限）。 */
  private runBackground(logId: bigint, send: () => Promise<void>): void {
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<void>((resolve) => {
      timer = setTimeout(() => {
        logger.error({ logId: logId.toString() }, '[doSendSms][后台发送超时]');
        resolve();
      }, SEND_TIMEOUT_MS);
    });
    const task = Promise.race([
      send().catch((error: unknown) => {
        logger.error({ logId: logId.toString(), err: error }, '[doSendSms][后台发送异常]');
      }),
      timeout,
    ]).finally(() => {
      clearTimeout(timer);
      this.sending.delete(task);
    });
    this.sending.add(task);
  }

  /**
   * SmsSendServiceImpl#doSendSms（SmsSendConsumer 异步执行）：建不出客户端（渠道已删除、配置不合法）时只记日志，短信日志
   * 停在 INIT（同 Java，异常在 try 之外）；发送出错记 EXCEPTION 与原因。
   */
  private async doSendSms(logId: bigint, mobile: string, channelId: bigint, apiTemplateId: string, params: KeyValue[]): Promise<void> {
    let client: SmsClient;
    try {
      client = await this.clientOfChannel(channelId);
    } catch (error) {
      logger.error({ logId: logId.toString(), channelId: channelId.toString(), err: error }, '[doSendSms][获得短信客户端失败]');
      return;
    }
    try {
      const result = await client.sendSms(logId, mobile, apiTemplateId, params);
      await this.updateSmsSendResult(logId, result.success, result.apiCode, result.apiMsg, result.apiRequestId, result.serialNo);
    } catch (error) {
      logger.error({ logId: logId.toString(), err: error }, '[doSendSms][发送短信异常]');
      await this.updateSmsSendResult(logId, false, 'EXCEPTION', rootCauseMessage(error), null, null);
    }
  }

  /** SmsLogServiceImpl#updateSmsSendResult：updateById，null 字段不写；后台执行，没有操作人。 */
  private async updateSmsSendResult(
    logId: bigint,
    success: boolean,
    apiSendCode: string | null,
    apiSendMsg: string | null,
    apiRequestId: string | null,
    apiSerialNo: string | null,
  ): Promise<void> {
    const now = this.now();
    const values: Record<string, unknown> = {
      send_status: success ? SmsSendStatus.SUCCESS : SmsSendStatus.FAILURE,
      send_time: now,
      ...updateAudit(now, null),
    };
    setIfNotNull(values, 'api_send_code', apiSendCode);
    setIfNotNull(values, 'api_send_msg', apiSendMsg);
    setIfNotNull(values, 'api_request_id', apiRequestId);
    setIfNotNull(values, 'api_serial_no', apiSerialNo);
    await this.repository.updateLog(this.manager, logId, null, values);
  }

  /**
   * SmsSendServiceImpl#receiveSmsStatus：按渠道编码的客户端解析回调，逐条更新接收结果，遇到错误即停止。只更新该渠道发出的
   * 日志（Java 只按日志编号或流水号，一个渠道的回调可以改写其它渠道的日志）。
   */
  async receiveSmsStatus(channelCode: string, text: string): Promise<void> {
    const results = this.clientOfCode(channelCode).parseReceiveStatus(text);
    for (const result of results) {
      await this.updateSmsReceiveResult(channelCode, result);
    }
  }

  /**
   * SmsLogServiceImpl#updateSmsReceiveResult：报文没有日志编号（或为 0）时按流水号找日志（selectOne，找不到时跳过）；按编号
   * 更新，日志不存在时不报错。查找与更新都限定日志的渠道编码为回调的渠道。
   */
  private async updateSmsReceiveResult(channelCode: string, result: SmsReceiveResult): Promise<void> {
    let id = result.logId ?? 0n;
    if (id === 0n) {
      if (result.serialNo === null) {
        return; // `api_serial_no = null` 匹配不到行
      }
      const found = await this.repository.selectLogIdBySerialNo(this.manager, result.serialNo, channelCode);
      if (found === null) {
        return;
      }
      id = found;
    }
    const values: Record<string, unknown> = {
      receive_status: result.success === true ? SmsReceiveStatus.SUCCESS : SmsReceiveStatus.FAILURE,
      ...updateAudit(this.now(), null),
    };
    setIfNotNull(values, 'receive_time', result.receiveTime === null ? null : result.receiveTime.toDbText());
    setIfNotNull(values, 'api_receive_code', result.errorCode);
    setIfNotNull(values, 'api_receive_msg', result.errorMsg);
    await this.repository.updateLog(this.manager, id, channelCode, values);
  }

  // ========== 短信日志 ==========

  getSmsLog(id: bigint): Promise<SmsLog | null> {
    return this.repository.selectLog(this.manager, this.clock, id);
  }

  getSmsLogPage(req: SmsLogPageQuery): Promise<PageResult<SmsLog>> {
    return this.repository.selectLogPage(this.manager, this.clock, req);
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

  /** HTTP 排空后（不再有新的发送）等待进行中的后台发送写完结果。 */
  async onApplicationShutdown(): Promise<void> {
    if (this.sending.size === 0) {
      return;
    }
    const finished = await this.waitIdle(STOP_TIMEOUT_MS);
    logger.info({ finished }, '短信的后台发送已停止等待');
  }
}
