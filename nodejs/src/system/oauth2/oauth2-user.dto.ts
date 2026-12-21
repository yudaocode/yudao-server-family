import { email, Field, length } from '../../framework/web/binding/dto.js';

/** OAuth2UserUpdateReqVO。 */
export class OAuth2UserUpdateReqVO {
  @Field('string', length(0, 30, '用户昵称长度不能超过 30 个字符'))
  nickname!: string | null;

  @Field('string', email('邮箱格式不正确'), length(0, 50, '邮箱长度不能超过 50 个字符'))
  email!: string | null;

  @Field('string', length(11, 11, '手机号长度必须 11 位'))
  mobile!: string | null;

  @Field('integer')
  sex!: number | null;
}

/** OAuth2UserInfoRespVO（字段顺序同 Java）。 */
export interface OAuth2UserInfoRespVO {
  id: bigint;
  username: string;
  nickname: string;
  email: string | null;
  mobile: string | null;
  sex: number | null;
  avatar: string | null;
  dept: { id: bigint; name: string } | null;
  posts: Array<{ id: bigint; name: string }> | null;
}
