import { Field, inEnum, length, notBlank, notNull } from '../../framework/web/binding/dto.js';
import type { Post } from './post.repository.js';

/** 校验注解与文案取自 Java PostSaveReqVO。 */
export class PostSaveReqVO {
  @Field('long')
  id!: bigint | null;

  @Field('string', notBlank('岗位名称不能为空'), length(0, 50, '岗位名称长度不能超过 50 个字符'))
  name!: string | null;

  @Field('string', notBlank('岗位编码不能为空'), length(0, 64, '岗位编码长度不能超过64个字符'))
  code!: string | null;

  @Field('integer', notNull('显示顺序不能为空'))
  sort!: number | null;

  @Field('integer', inEnum([0, 1]))
  status!: number | null;

  @Field('string')
  remark!: string | null;
}

/** PostRespVO（字段顺序同 Java）。 */
export interface PostRespVO {
  id: bigint;
  name: string;
  code: string;
  sort: number;
  status: number;
  remark: string | null;
  createTime: Date;
}

export function postResp(post: Post): PostRespVO {
  return {
    id: post.id,
    name: post.name,
    code: post.code,
    sort: post.sort,
    status: post.status,
    remark: post.remark,
    createTime: post.createTime,
  };
}

/** PostSimpleRespVO。 */
export interface PostSimpleRespVO {
  id: bigint;
  name: string;
}

export function postSimple(post: Post): PostSimpleRespVO {
  return { id: post.id, name: post.name };
}
