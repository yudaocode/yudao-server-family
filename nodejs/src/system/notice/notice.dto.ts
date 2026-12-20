import { Field, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { Notice } from './notice.repository.js';

/** 校验注解与文案取自 Java NoticeSaveReqVO（content、status 没有校验）。 */
export class NoticeSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('公告标题不能为空'), length(0, 50, '公告标题不能超过50个字符'))
  title!: string | null;

  @Field('integer', notNull('公告类型不能为空'))
  type!: number | null;

  @Field('string')
  content!: string | null;

  @Field('integer')
  status!: number | null;
}

/** NoticeRespVO（字段顺序同 Java）。 */
export interface NoticeRespVO {
  id: bigint;
  title: string;
  type: number;
  content: string;
  status: number;
  createTime: Date;
}

/**
 * 公告推送的内容：NoticeDO 经 Spring 的 ObjectMapper 序列化，Jackson 先输出父类 BaseDO 的字段（属性顺序经
 * output/go/notice-json-probe 实跑核对）；查到的行都未删除，deleted 恒为 false。
 */
export function noticePushContent(notice: Notice): Record<string, unknown> {
  return {
    createTime: notice.createTime,
    updateTime: notice.updateTime,
    creator: notice.creator,
    updater: notice.updater,
    deleted: false,
    id: notice.id,
    title: notice.title,
    type: notice.type,
    content: notice.content,
    status: notice.status,
  };
}

export function noticeResp(notice: Notice): NoticeRespVO {
  return {
    id: notice.id,
    title: notice.title,
    type: notice.type,
    content: notice.content,
    status: notice.status,
    createTime: notice.createTime,
  };
}
