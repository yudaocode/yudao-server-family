import { SystemError } from '../../framework/common/exception/service-exception.js';
import { JavaValue, parseJavaJson } from '../../framework/common/util/json/json-value.js';
import { hasText, hutoolTrim } from '../../framework/common/util/string/string.js';
import { email, Field, notEmpty, notNull, type Rule } from '../../framework/web/binding/dto.js';
import { decodeParams } from '../notify/notify-params.js';
import type { MailAccount, MailLog, MailTemplate } from './mail.repository.js';

/** @Min（整数）：null 通过。 */
function min(bound: number, message: string): Rule {
  return { message, test: (value) => value === null || value === undefined || (typeof value === 'number' && value >= bound) };
}

/** @Max（整数）：null 通过。 */
function max(bound: number, message: string): Rule {
  return { message, test: (value) => value === null || value === undefined || (typeof value === 'number' && value <= bound) };
}

/** @NotEmpty（集合）：不为 null 且至少有一个成员（null 成员也算）。 */
function notEmptyList(message: string): Rule {
  return { message, test: (value) => Array.isArray(value) && value.length > 0 };
}

export class MailAccountSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('邮箱不能为空'), email('必须是 Email 格式'))
  mail!: string | null;

  @Field('string', notNull('用户名不能为空'))
  username!: string | null;

  @Field('string', notNull('密码必填'))
  password!: string | null;

  @Field('string', notNull('SMTP 服务器域名不能为空'))
  host!: string | null;

  @Field('integer', notNull('SMTP 服务器端口不能为空'))
  port!: number | null;

  @Field('boolean', notNull('是否开启 ssl 必填'))
  sslEnable!: boolean | null;

  @Field('boolean', notNull('是否开启 starttls 必填'))
  starttlsEnable!: boolean | null;

  @Field('integer', notNull('SMTP 读取超时不能为空'), min(0, 'SMTP 读取超时不能小于 0'), max(65535, 'SMTP 读取超时不能大于 65535'))
  timeout!: number | null;
}

export class MailTemplateSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('名称不能为空'))
  name!: string | null;

  @Field('string', notNull('模版编号不能为空'))
  code!: string | null;

  @Field('long', notNull('发送的邮箱账号编号不能为空'))
  accountId!: bigint | null;

  @Field('string')
  nickname!: string | null;

  @Field('string', notEmpty('标题不能为空'))
  title!: string | null;

  @Field('string', notEmpty('内容不能为空'))
  content!: string | null;

  @Field('integer', notNull('状态不能为空'))
  status!: number | null;

  @Field('string')
  remark!: string | null;
}

export class MailTemplateSendReqVO {
  @Field('stringList', notEmptyList('接收邮箱不能为空'))
  toMails!: Array<string | null> | null;

  @Field('stringList')
  ccMails!: Array<string | null> | null;

  @Field('stringList')
  bccMails!: Array<string | null> | null;

  @Field('string', notNull('模板编码不能为空'))
  templateCode!: string | null;

  /** `Map<String, Object>`，由 `JsonBodyWithJavaMap` 另行读取（这里只占位）。 */
  @Field('any')
  templateParams!: unknown;
}

/** MailAccountRespVO（字段顺序同 Java，含明文密码）。 */
export interface MailAccountRespVO {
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

export function accountResp(row: MailAccount): MailAccountRespVO {
  return {
    id: row.id,
    mail: row.mail,
    username: row.username,
    password: row.password,
    host: row.host,
    port: row.port,
    sslEnable: row.sslEnable,
    starttlsEnable: row.starttlsEnable,
    timeout: row.timeout,
    createTime: row.createTime,
  };
}

/** MailAccountSimpleRespVO。 */
export interface MailAccountSimpleRespVO {
  id: bigint;
  mail: string;
}

/** MailTemplateRespVO（字段顺序同 Java）。 */
export interface MailTemplateRespVO {
  id: bigint;
  name: string;
  code: string;
  accountId: bigint;
  nickname: string | null;
  title: string;
  content: string;
  params: Array<string | null> | null;
  status: number;
  remark: string | null;
  createTime: Date;
}

/** MailTemplateDO 转 MailTemplateRespVO：params 列不是字符串数组时报错（JacksonTypeHandler 解析失败，系统异常）。 */
export function templateResp(row: MailTemplate): MailTemplateRespVO {
  return {
    id: row.id,
    name: row.name,
    code: row.code,
    accountId: row.accountId,
    nickname: row.nickname,
    title: row.title,
    content: row.content,
    params: decodeParams(row.params),
    status: row.status,
    remark: row.remark,
    createTime: row.createTime,
  };
}

/** MailTemplateSimpleRespVO。 */
export interface MailTemplateSimpleRespVO {
  id: bigint;
  name: string;
  code: string;
}

/** MailLogRespVO（字段顺序同 Java）。templateParams 按库里的 JSON 读回后再写出。 */
export interface MailLogRespVO {
  id: bigint;
  userId: bigint | null;
  userType: number | null;
  toMails: string[] | null;
  ccMails: string[] | null;
  bccMails: string[] | null;
  accountId: bigint;
  fromMail: string;
  templateId: bigint;
  templateCode: string;
  templateNickname: string | null;
  templateTitle: string;
  templateContent: string;
  templateParams: JavaValue;
  sendStatus: number;
  sendTime: Date | null;
  sendMessageId: string | null;
  sendException: string | null;
  createTime: Date;
}

/**
 * StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、去掉首尾空白（Hutool CharUtil.isBlankChar）并丢弃空项
 * （StrUtil.splitTrim）。
 */
export function splitMails(text: string | null): string[] | null {
  if (text === null) {
    return null;
  }
  return text
    .split(',')
    .map((item) => hutoolTrim(item))
    .filter((item) => item !== '');
}

/** 读取邮件日志的模板参数（JacksonTypeHandler，`Map<String, Object>`）：NULL 与空白文本为 null。 */
export function decodeMailTemplateParams(text: string | null): JavaValue {
  if (text === null || !hasText(text)) {
    return JavaValue.NULL;
  }
  const value = parseJavaJson(text);
  if (!value.isNull && value.kind !== 'object') {
    throw new SystemError('system_mail_log.template_params 不是 JSON 对象');
  }
  return value;
}

/** MailLogDO 转 MailLogRespVO：template_params 不是 JSON 对象时报错（系统异常）。 */
export function logResp(row: MailLog): MailLogRespVO {
  return {
    id: row.id,
    userId: row.userId,
    userType: row.userType,
    toMails: splitMails(row.toMails),
    ccMails: splitMails(row.ccMails),
    bccMails: splitMails(row.bccMails),
    accountId: row.accountId,
    fromMail: row.fromMail,
    templateId: row.templateId,
    templateCode: row.templateCode,
    templateNickname: row.templateNickname,
    templateTitle: row.templateTitle,
    templateContent: row.templateContent,
    templateParams: decodeMailTemplateParams(row.templateParams),
    sendStatus: row.sendStatus,
    sendTime: row.sendTime,
    sendMessageId: row.sendMessageId,
    sendException: row.sendException,
    createTime: row.createTime,
  };
}
