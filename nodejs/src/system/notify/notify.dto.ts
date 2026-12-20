import type { JavaValue } from '../../framework/common/util/json/json-value.js';
import { Field, inEnum, notEmpty, notNull } from '../../framework/web/binding/dto.js';
import { decodeParams, decodeTemplateParams } from './notify-params.js';
import type { NotifyMessage } from './notify-message.repository.js';
import type { NotifyTemplate } from './notify-template.repository.js';

/** 校验注解与文案取自 Java NotifyTemplateSaveReqVO。 */
export class NotifyTemplateSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notEmpty('模版名称不能为空'))
  name!: string | null;

  @Field('string', notNull('模版编码不能为空'))
  code!: string | null;

  @Field('integer', notNull('模版类型不能为空'))
  type!: number | null;

  @Field('string', notEmpty('发送人名称不能为空'))
  nickname!: string | null;

  @Field('string', notEmpty('模版内容不能为空'))
  content!: string | null;

  @Field('integer', notNull('状态不能为空'), inEnum([0, 1], '状态必须是 [0, 1]'))
  status!: number | null;

  @Field('string')
  remark!: string | null;
}

/**
 * NotifyTemplateSendReqVO。templateParams 是 `Map<String, Object>`，由 `bindJsonBodyWithJavaMap` 另行读取
 * （这里的字段只占位）。
 */
export class NotifyTemplateSendReqVO {
  @Field('long', notNull('用户id不能为空'))
  userId!: bigint | null;

  @Field('integer', notNull('用户类型不能为空'))
  userType!: number | null;

  @Field('string', notEmpty('模板编码不能为空'))
  templateCode!: string | null;

  @Field('any')
  templateParams!: unknown;
}

/** NotifyTemplateRespVO（字段顺序同 Java）。 */
export interface NotifyTemplateRespVO {
  id: bigint;
  name: string;
  code: string;
  type: number;
  nickname: string;
  content: string;
  params: Array<string | null> | null;
  status: number;
  remark: string | null;
  createTime: Date;
}

/** NotifyTemplateDO 转 NotifyTemplateRespVO：params 列不是字符串数组时报错（JacksonTypeHandler 解析失败，系统异常）。 */
export function templateResp(template: NotifyTemplate): NotifyTemplateRespVO {
  return {
    id: template.id,
    name: template.name,
    code: template.code,
    type: template.type,
    nickname: template.nickname,
    content: template.content,
    params: decodeParams(template.params),
    status: template.status,
    remark: template.remark,
    createTime: template.createTime,
  };
}

/** NotifyTemplateSimpleRespVO。 */
export interface NotifyTemplateSimpleRespVO {
  id: bigint;
  name: string;
  code: string;
}

/** NotifyMessageRespVO（字段顺序同 Java）。templateParams 按库里的 JSON 读回后再写出（yudao ObjectMapper）。 */
export interface NotifyMessageRespVO {
  id: bigint;
  userId: bigint;
  userType: number;
  templateId: bigint;
  templateCode: string;
  templateNickname: string;
  templateContent: string;
  templateType: number;
  templateParams: JavaValue;
  readStatus: boolean;
  readTime: Date | null;
  createTime: Date;
}

/** NotifyMessageDO 转 NotifyMessageRespVO：template_params 不是 JSON 对象时报错（JacksonTypeHandler 解析失败，系统异常）。 */
export function messageResp(message: NotifyMessage): NotifyMessageRespVO {
  return {
    id: message.id,
    userId: message.userId,
    userType: message.userType,
    templateId: message.templateId,
    templateCode: message.templateCode,
    templateNickname: message.templateNickname,
    templateContent: message.templateContent,
    templateType: message.templateType,
    templateParams: decodeTemplateParams(message.templateParams),
    readStatus: message.readStatus,
    readTime: message.readTime,
    createTime: message.createTime,
  };
}
