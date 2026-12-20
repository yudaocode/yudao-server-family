import { Field, inEnum, notEmpty, notNull, type SelfChecking } from '../../framework/web/binding/dto.js';
import { SOCIAL_TYPES } from '../enums/index.js';
import { scrubJson } from './provider/json.js';
import { SocialType } from './provider/types.js';
import type { SocialClientRow, SocialUserRow } from './social.repository.js';

/** 授权码与 state 在提交给平台前限制长度（Java 不限制；表里这两列是 varchar(256)）。 */
export const AUTH_PARAM_MAX_CHARS = 256;
export const AUTH_CODE_TOO_LONG = '授权码长度不能超过 256 个字符';
export const AUTH_STATE_TOO_LONG = 'state 长度不能超过 256 个字符';

/** 授权码、state 不超过 256 个字符（null 通过）。 */
export function withinAuthParamLen(value: string | null): boolean {
  return value === null || [...value].length <= AUTH_PARAM_MAX_CHARS;
}

/** 授权码与 state 的长度（与 Go 相同的额外限制，见 nodejs/AGENTS.md「社交登录」）。 */
export function checkAuthParamLen(code: string | null, state: string | null): string | null {
  if (!withinAuthParamLen(code)) {
    return AUTH_CODE_TOO_LONG;
  }
  if (!withinAuthParamLen(state)) {
    return AUTH_STATE_TOO_LONG;
  }
  return null;
}

const USER_TYPES = [1, 2];
const COMMON_STATUSES = [0, 1];

export class SocialClientSaveReqVO implements SelfChecking {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('应用名不能为空'))
  name!: string | null;

  @Field('integer', notNull('社交平台的类型不能为空'), inEnum(SOCIAL_TYPES))
  socialType!: number | null;

  @Field('integer', notNull('用户类型不能为空'), inEnum(USER_TYPES))
  userType!: number | null;

  @Field('string', notNull('客户端编号不能为空'))
  clientId!: string | null;

  @Field('string', notNull('客户端密钥不能为空'))
  clientSecret!: string | null;

  @Field('string')
  agentId!: string | null;

  @Field('string')
  publicKey!: string | null;

  @Field('integer', notNull('状态不能为空'), inEnum(COMMON_STATUSES))
  status!: number | null;

  /** @AssertTrue isAgentIdValid、isPublicKeyValid（StrUtil.isEmpty）。 */
  check(): string | null {
    if (this.socialType === SocialType.WECHAT_ENTERPRISE && (this.agentId === null || this.agentId === '')) {
      return 'agentId 不能为空';
    }
    if (this.socialType === SocialType.ALIPAY_MINI && (this.publicKey === null || this.publicKey === '')) {
      return 'publicKey 不能为空';
    }
    return null;
  }
}

/** 与 Java 一样返回密钥（编辑表单回显）。 */
export interface SocialClientRespVO {
  id: bigint;
  name: string;
  socialType: number;
  userType: number;
  clientId: string;
  clientSecret: string;
  agentId: string | null;
  publicKey: string | null;
  status: number;
  createTime: Date;
}

export function socialClientResp(row: SocialClientRow): SocialClientRespVO {
  return {
    id: row.id,
    name: row.name,
    socialType: row.socialType,
    userType: row.userType,
    clientId: row.clientId,
    clientSecret: row.clientSecret,
    agentId: row.agentId,
    publicKey: row.publicKey,
    status: row.status,
    createTime: row.createTime,
  };
}

export class SocialUserBindReqVO implements SelfChecking {
  @Field('integer', notNull('社交平台的类型不能为空'), inEnum(SOCIAL_TYPES))
  type!: number | null;

  @Field('string', notEmpty('授权码不能为空'))
  code!: string | null;

  @Field('string', notEmpty('state 不能为空'))
  state!: string | null;

  check(): string | null {
    return checkAuthParamLen(this.code, this.state);
  }
}

/** 接口参数没有 @Valid，不校验。 */
export class SocialUserUnbindReqVO {
  @Field('integer')
  type!: number | null;

  @Field('string')
  openid!: string | null;
}

/** 管理后台 - 社交绑定登录（AuthSocialLoginReqVO）。 */
export class AuthSocialLoginReqVO implements SelfChecking {
  @Field('integer', notNull('社交平台的类型不能为空'), inEnum(SOCIAL_TYPES))
  type!: number | null;

  @Field('string', notEmpty('授权码不能为空'))
  code!: string | null;

  @Field('string', notEmpty('state 不能为空'))
  state!: string | null;

  check(): string | null {
    return checkAuthParamLen(this.code, this.state);
  }
}

/**
 * 绑定列表只填编号、类型、openid、昵称、头像，其余为 null（同 Java）。详情与分页不返回可复用的授权材料：token、code、
 * state 为 null，原始数据去掉凭据字段、不是合法 JSON 时为 null（库里可能有 Java 写入的完整令牌）。
 */
export interface SocialUserRespVO {
  id: bigint;
  type: number;
  openid: string;
  token: string | null;
  rawTokenInfo: string | null;
  nickname: string;
  avatar: string | null;
  rawUserInfo: string | null;
  code: string | null;
  state: string | null;
  createTime: Date | null;
  updateTime: Date | null;
}

/** 详情、分页。 */
export function socialUserResp(row: SocialUserRow): SocialUserRespVO {
  return {
    id: row.id,
    type: row.type,
    openid: row.openid,
    token: null,
    rawTokenInfo: scrubJson(row.rawTokenInfo),
    nickname: row.nickname,
    avatar: row.avatar,
    rawUserInfo: scrubJson(row.rawUserInfo),
    code: null,
    state: null,
    createTime: row.createTime,
    updateTime: row.updateTime,
  };
}

/** get-bind-list 的精简信息。 */
export function socialUserBrief(row: SocialUserRow): SocialUserRespVO {
  return {
    id: row.id,
    type: row.type,
    openid: row.openid,
    token: null,
    rawTokenInfo: null,
    nickname: row.nickname,
    avatar: row.avatar,
    rawUserInfo: null,
    code: null,
    state: null,
    createTime: null,
    updateTime: null,
  };
}
