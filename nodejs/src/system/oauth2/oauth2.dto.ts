import { isEmpty, isTypeJson } from '../../framework/common/util/string/string.js';
import { isParsableUrl } from '../../framework/common/util/http/url-spec.js';
import { Field, notNull, type Rule, type SelfChecking, url } from '../../framework/web/binding/dto.js';
import { decodeParams } from '../notify/notify-params.js';
import type { OAuth2ClientRow } from './oauth2-client.repository.js';

/** `List<@NotEmpty String>`：列表为 null 时通过；成员为 null 或空串时不通过。 */
function itemsNotEmpty(message: string): Rule {
  return {
    message,
    test: (value) => value === null || value === undefined || (value as unknown[]).every((item) => typeof item === 'string' && item.length > 0),
  };
}

/** `List<@URL String>`：列表为 null 时通过；成员为 null、空串或能按 java.net.URL 解析时通过。 */
function itemsUrl(message: string): Rule {
  return {
    message,
    test: (value) =>
      value === null ||
      value === undefined ||
      (value as unknown[]).every((item) => item === null || item === '' || (typeof item === 'string' && isParsableUrl(item))),
  };
}

export class OAuth2ClientSaveReqVO implements SelfChecking {
  @Field('long')
  id!: bigint | null;

  @Field('string', notNull('客户端编号不能为空'))
  clientId!: string | null;

  @Field('string', notNull('客户端密钥不能为空'))
  secret!: string | null;

  @Field('string', notNull('应用名不能为空'))
  name!: string | null;

  @Field('string', notNull('应用图标不能为空'), url('应用图标的地址不正确'))
  logo!: string | null;

  @Field('string')
  description!: string | null;

  @Field('integer', notNull('状态不能为空'))
  status!: number | null;

  @Field('integer', notNull('访问令牌的有效期不能为空'))
  accessTokenValiditySeconds!: number | null;

  @Field('integer', notNull('刷新令牌的有效期不能为空'))
  refreshTokenValiditySeconds!: number | null;

  @Field(
    'stringList',
    notNull('可重定向的 URI 地址不能为空'),
    itemsNotEmpty('重定向的 URI 不能为空'),
    itemsUrl('重定向的 URI 格式不正确'),
  )
  redirectUris!: Array<string | null> | null;

  @Field('stringList', notNull('授权类型不能为空'))
  authorizedGrantTypes!: Array<string | null> | null;

  @Field('stringList')
  scopes!: Array<string | null> | null;

  @Field('stringList')
  autoApproveScopes!: Array<string | null> | null;

  @Field('stringList')
  authorities!: Array<string | null> | null;

  @Field('stringList')
  resourceIds!: Array<string | null> | null;

  @Field('string')
  additionalInformation!: string | null;

  /** @AssertTrue isAdditionalInformationJson：StrUtil.isEmpty 或 JsonUtils.isJson（hutool JSONUtil.isTypeJSON）。 */
  check(): string | null {
    const value = this.additionalInformation;
    return isEmpty(value) || isTypeJson(value!) ? null : '附加信息必须是 JSON 格式';
  }
}

/** OAuth2ClientRespVO（字段顺序同 Java）。 */
export interface OAuth2ClientRespVO {
  id: bigint;
  clientId: string;
  secret: string;
  name: string;
  logo: string;
  description: string | null;
  status: number;
  accessTokenValiditySeconds: number;
  refreshTokenValiditySeconds: number;
  redirectUris: Array<string | null> | null;
  authorizedGrantTypes: Array<string | null> | null;
  scopes: Array<string | null> | null;
  autoApproveScopes: Array<string | null> | null;
  authorities: Array<string | null> | null;
  resourceIds: Array<string | null> | null;
  additionalInformation: string | null;
  createTime: Date;
}

/** OAuth2ClientDO 转 OAuth2ClientRespVO：列表列按 JacksonTypeHandler 读取，不是字符串数组时按系统异常。 */
export function oauth2ClientResp(row: OAuth2ClientRow): OAuth2ClientRespVO {
  return {
    id: row.id,
    clientId: row.clientId,
    secret: row.secret,
    name: row.name,
    logo: row.logo,
    description: row.description,
    status: row.status,
    accessTokenValiditySeconds: row.accessTokenValiditySeconds,
    refreshTokenValiditySeconds: row.refreshTokenValiditySeconds,
    redirectUris: decodeParams(row.redirectUris),
    authorizedGrantTypes: decodeParams(row.authorizedGrantTypes),
    scopes: decodeParams(row.scopes),
    autoApproveScopes: decodeParams(row.autoApproveScopes),
    authorities: decodeParams(row.authorities),
    resourceIds: decodeParams(row.resourceIds),
    additionalInformation: row.additionalInformation,
    createTime: row.createTime,
  };
}

/** OAuth2AccessTokenRespVO（字段顺序同 Java）。 */
export interface OAuth2AccessTokenRespVO {
  id: bigint;
  accessToken: string;
  refreshToken: string;
  userId: bigint;
  userType: number;
  clientId: string;
  createTime: Date;
  expiresTime: Date;
}
