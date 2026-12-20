import { JavaValue } from '../../framework/common/util/json/json-value.js';
import { Field, notNull, url } from '../../framework/web/binding/dto.js';
import { SMS_SCENE_TEMPLATE_CODES } from '../enums/index.js';
import { decodeParams, decodeTemplateParams } from '../notify/notify-params.js';
import type { SmsChannel, SmsLog, SmsTemplate } from './sms.repository.js';
import { CODE_PARAM, MASKED_VALUE } from './sms.service.js';

export class SmsChannelSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('短信签名不能为空'))
  signature!: string | null;

  @Field('string', notNull('渠道编码不能为空'))
  code!: string | null;

  @Field('integer', notNull('启用状态不能为空'))
  status!: number | null;

  @Field('string')
  remark!: string | null;

  @Field('string', notNull('短信 API 的账号不能为空'))
  apiKey!: string | null;

  @Field('string')
  apiSecret!: string | null;

  @Field('string', url('回调 URL 格式不正确'))
  callbackUrl!: string | null;
}

export class SmsTemplateSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('integer', notNull('短信类型不能为空'))
  type!: number | null;

  @Field('integer', notNull('开启状态不能为空'))
  status!: number | null;

  @Field('string', notNull('模板编码不能为空'))
  code!: string | null;

  @Field('string', notNull('模板名称不能为空'))
  name!: string | null;

  @Field('string', notNull('模板内容不能为空'))
  content!: string | null;

  @Field('string')
  remark!: string | null;

  @Field('string', notNull('短信 API 的模板编号不能为空'))
  apiTemplateId!: string | null;

  @Field('long', notNull('短信渠道编号不能为空'))
  channelId!: bigint | null;
}

export class SmsTemplateSendReqVO {
  @Field('string', notNull('手机号不能为空'))
  mobile!: string | null;

  @Field('string', notNull('模板编码不能为空'))
  templateCode!: string | null;

  /** `Map<String, Object>`，由 `JsonBodyWithJavaMap` 另行读取（这里只占位）。 */
  @Field('any')
  templateParams!: unknown;
}

/** SmsChannelRespVO（字段顺序同 Java）。 */
export interface SmsChannelRespVO {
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

export function channelResp(row: SmsChannel): SmsChannelRespVO {
  return {
    id: row.id,
    signature: row.signature,
    code: row.code,
    status: row.status,
    remark: row.remark,
    apiKey: row.apiKey,
    apiSecret: row.apiSecret,
    callbackUrl: row.callbackUrl,
    createTime: row.createTime,
  };
}

/** SmsChannelSimpleRespVO。 */
export interface SmsChannelSimpleRespVO {
  id: bigint;
  signature: string;
  code: string;
}

/** SmsTemplateRespVO（字段顺序同 Java）。 */
export interface SmsTemplateRespVO {
  id: bigint;
  type: number;
  status: number;
  code: string;
  name: string;
  content: string;
  params: Array<string | null> | null;
  remark: string | null;
  apiTemplateId: string;
  channelId: bigint;
  channelCode: string;
  createTime: Date;
}

/** SmsTemplateDO 转 SmsTemplateRespVO：params 列不是字符串数组时报错（JacksonTypeHandler 解析失败，系统异常）。 */
export function templateResp(row: SmsTemplate): SmsTemplateRespVO {
  return {
    id: row.id,
    type: row.type,
    status: row.status,
    code: row.code,
    name: row.name,
    content: row.content,
    params: decodeParams(row.params),
    remark: row.remark,
    apiTemplateId: row.apiTemplateId,
    channelId: row.channelId,
    channelCode: row.channelCode,
    createTime: row.createTime,
  };
}

/** SmsTemplateSimpleRespVO。 */
export interface SmsTemplateSimpleRespVO {
  id: bigint;
  name: string;
  code: string;
}

/** SmsLogRespVO（字段顺序同 Java）。templateParams 按库里的 JSON 读回后再写出。 */
export interface SmsLogRespVO {
  id: bigint;
  channelId: bigint;
  channelCode: string;
  templateId: bigint;
  templateCode: string;
  templateType: number;
  templateContent: string;
  templateParams: JavaValue;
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

/** 是否为认证验证码场景的模板编码（SmsSceneEnum）。 */
function isCodeTemplate(templateCode: string): boolean {
  return [...SMS_SCENE_TEMPLATE_CODES.values()].includes(templateCode);
}

/**
 * 认证验证码模板的日志：参数里的 code 换成 {@link MASKED_VALUE}，正文里出现的该值同样替换（宁可多遮）；库里 Java 或旧版
 * 写入的明文不返回。其它模板原样返回。
 */
export function maskStoredCode(templateCode: string, params: JavaValue, content: string): [JavaValue, string] {
  if (!isCodeTemplate(templateCode)) {
    return [params, content];
  }
  const value = params.get(CODE_PARAM);
  if (value.isNull) {
    return [params, content];
  }
  const text = value.toJavaString();
  const masked = text !== '' && text !== MASKED_VALUE ? content.split(text).join(MASKED_VALUE) : content;
  return [params.with(CODE_PARAM, JavaValue.string(MASKED_VALUE)), masked];
}

/** SmsLogDO 转 SmsLogRespVO：template_params 不是 JSON 对象时报错（JacksonTypeHandler 解析失败，系统异常）。 */
export function logResp(row: SmsLog): SmsLogRespVO {
  const [templateParams, templateContent] = maskStoredCode(row.templateCode, decodeTemplateParams(row.templateParams), row.templateContent);
  return {
    id: row.id,
    channelId: row.channelId,
    channelCode: row.channelCode,
    templateId: row.templateId,
    templateCode: row.templateCode,
    templateType: row.templateType,
    templateContent,
    templateParams,
    apiTemplateId: row.apiTemplateId,
    mobile: row.mobile,
    userId: row.userId,
    userType: row.userType,
    sendStatus: row.sendStatus,
    sendTime: row.sendTime,
    apiSendCode: row.apiSendCode,
    apiSendMsg: row.apiSendMsg,
    apiRequestId: row.apiRequestId,
    apiSerialNo: row.apiSerialNo,
    receiveStatus: row.receiveStatus,
    receiveTime: row.receiveTime,
    apiReceiveCode: row.apiReceiveCode,
    apiReceiveMsg: row.apiReceiveMsg,
    createTime: row.createTime,
  };
}
