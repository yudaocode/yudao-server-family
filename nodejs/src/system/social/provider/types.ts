/**
 * 社交平台授权，对应 JustAuth 1.16 的 AuthRequest 各平台实现与 Redis 版 AuthStateCache，按 Go
 * `internal/system/social/provider` 移植：
 *
 *   - 支持钉钉（新版 DINGTALK_V2）、企业微信扫码、微信公众号、微信小程序的授权码登录，以及 Gitee、微信开放平台、QQ、
 *     微博的授权地址生成（这四个平台没有 yaml 的 ignore-check-redirect-uri，登录、绑定时回调地址为空，与 Java 一样
 *     在构造请求时报 Illegal redirect uri）。支付宝小程序不支持，由 service 拒绝。
 *   - 各平台的 ignore-check-redirect-uri、ignore-check-state 取 Java application-*.yaml 的 justauth.type.*；
 *     凭据只来自 system_social_client，不内置 yaml 里的示例密钥。
 *   - 授权 state 写入 Redis social_auth_state:{state}，24 小时过期，值为租户、用户类型、平台与社交客户端；登录、绑定时
 *     值与本次请求一致才原子删除（Lua 比较并删除），一个 state 只能用一次，上下文不符的请求不通过也不消耗它。
 *   - 平台返回的错误只给本地文案与平台错误码，平台的 message/errmsg 原文不进入返回与日志；网络错误与非 JSON 响应给本地
 *     文案，运行日志只记固定分类。
 */

/** 社交平台类型，对应 Java SocialTypeEnum。 */
export const SocialType = {
  GITEE: 10,
  DINGTALK: 20,
  WECHAT_ENTERPRISE: 30,
  WECHAT_MP: 31,
  WECHAT_OPEN: 32,
  WECHAT_MINI: 34,
  ALIPAY_MINI: 40,
  QQ: 50,
  WEIBO: 60,
} as const;

export const ALL_SOCIAL_TYPES: readonly number[] = Object.values(SocialType);

/** 社交平台，对应 JustAuth 的 AuthDefaultSource；值为 source 名（错误文案的后缀）。 */
export type Source =
  | 'GITEE'
  | 'DINGTALK_V2'
  | 'WECHAT_ENTERPRISE'
  | 'WECHAT_MP'
  | 'WECHAT_OPEN'
  | 'WECHAT_MINI_PROGRAM'
  | 'ALIPAY'
  | 'QQ'
  | 'WEIBO';

const SOURCES: ReadonlyMap<number, Source> = new Map<number, Source>([
  [SocialType.GITEE, 'GITEE'],
  [SocialType.DINGTALK, 'DINGTALK_V2'],
  [SocialType.WECHAT_ENTERPRISE, 'WECHAT_ENTERPRISE'],
  [SocialType.WECHAT_MP, 'WECHAT_MP'],
  [SocialType.WECHAT_OPEN, 'WECHAT_OPEN'],
  [SocialType.WECHAT_MINI, 'WECHAT_MINI_PROGRAM'],
  [SocialType.ALIPAY_MINI, 'ALIPAY'],
  [SocialType.QQ, 'QQ'],
  [SocialType.WEIBO, 'WEIBO'],
]);

/** 按社交平台类型取平台，类型未知时为 null。 */
export function sourceOf(socialType: number): Source | null {
  return SOURCES.get(socialType) ?? null;
}

/** yaml 的 ignore-check-redirect-uri（小程序另由 Java AuthRequestFactory 强制打开）。 */
export function ignoreCheckRedirectUri(source: Source): boolean {
  return ['DINGTALK_V2', 'WECHAT_ENTERPRISE', 'WECHAT_MP', 'WECHAT_MINI_PROGRAM', 'ALIPAY'].includes(source);
}

/** yaml 的 ignore-check-state。 */
export function ignoreCheckState(source: Source): boolean {
  return source === 'WECHAT_MINI_PROGRAM' || source === 'ALIPAY';
}

/** 社交客户端的凭据（client_id、client_secret、agent_id、public_key）。含密钥，不要写进日志。 */
export interface Credentials {
  readonly clientId: string;
  readonly clientSecret: string;
  readonly agentId: string;
  readonly publicKey: string;
}

/** Go unicode.IsSpace 的字符（strings.TrimSpace 去掉的首尾字符）。 */
function isGoSpace(code: number): boolean {
  return (
    (code >= 0x09 && code <= 0x0d) ||
    code === 0x20 ||
    code === 0x85 ||
    code === 0xa0 ||
    code === 0x1680 ||
    (code >= 0x2000 && code <= 0x200a) ||
    code === 0x2028 ||
    code === 0x2029 ||
    code === 0x202f ||
    code === 0x205f ||
    code === 0x3000
  );
}

/** Go strings.TrimSpace。 */
export function goTrimSpace(value: string): string {
  let start = 0;
  let end = value.length;
  while (start < end && isGoSpace(value.charCodeAt(start))) {
    start++;
  }
  while (end > start && isGoSpace(value.charCodeAt(end - 1))) {
    end--;
  }
  return value.slice(start, end);
}

function isBlank(value: string): boolean {
  return goTrimSpace(value) === '';
}

/** 社交客户端配置是否完整（Java buildAuthRequest）：客户端编号、密钥非空白；企业微信还要 agentId，支付宝还要公钥。 */
export function credentialsComplete(credentials: Credentials, source: Source): boolean {
  let ok = !isBlank(credentials.clientId) && !isBlank(credentials.clientSecret);
  if (source === 'WECHAT_ENTERPRISE') {
    ok = ok && !isBlank(credentials.agentId);
  }
  if (source === 'ALIPAY') {
    ok = ok && !isBlank(credentials.publicKey);
  }
  return ok;
}

/** JustAuth AuthResponseStatus 中用到的项。 */
export const AuthStatus = {
  FAILURE: 5000,
  PARAMETER_INCOMPLETE: 5002,
  UNIDENTIFIED_PLATFORM: 5005,
  ILLEGAL_REDIRECT_URI: 5006,
  ILLEGAL_CODE: 5008,
  ILLEGAL_STATE: 5009,
} as const;

/**
 * 授权失败，对应 JustAuth 失败的 AuthResponse。message 已带 " [SOURCE]" 后缀（JustAuth 带时）；service 层按 Java 的
 * SOCIAL_USER_AUTH_FAILURE 把它作为原因返回，code 只用于日志。
 */
export class AuthError extends Error {
  constructor(
    readonly code: number,
    message: string,
  ) {
    super(message);
    this.name = 'AuthError';
  }
}

export function statusError(code: number, message: string, source: Source): AuthError {
  return new AuthError(code, `${message} [${source}]`);
}

/** 对应 new AuthException(errorMsg, source)。 */
export function failure(message: string, source: Source): AuthError {
  return new AuthError(AuthStatus.FAILURE, `${message} [${source}]`);
}

/** 小程序、支付宝没有授权地址（JustAuth 抛 UnsupportedOperationException）。 */
export class AuthorizeUnsupportedError extends Error {
  constructor() {
    super('该平台不支持获取授权 url');
    this.name = 'AuthorizeUnsupportedError';
  }
}

/** 对应 JustAuth AuthToken。JSON 序列化与 Jackson 一致：字段按声明顺序，null 也输出。含令牌，不要写进日志。 */
export interface AuthToken {
  accessToken: string | null;
  expireIn: number;
  refreshToken: string | null;
  refreshTokenExpireIn: number;
  uid: string | null;
  openId: string | null;
  accessCode: string | null;
  unionId: string | null;
  scope: string | null;
  tokenType: string | null;
  idToken: string | null;
  macAlgorithm: string | null;
  macKey: string | null;
  code: string | null;
  snapshotUser: boolean;
  oauthToken: string | null;
  oauthTokenSecret: string | null;
  userId: string | null;
  screenName: string | null;
  oauthCallbackConfirmed: boolean | null;
  username: string | null;
  corpId: string | null;
}

export function emptyToken(): AuthToken {
  return {
    accessToken: null,
    expireIn: 0,
    refreshToken: null,
    refreshTokenExpireIn: 0,
    uid: null,
    openId: null,
    accessCode: null,
    unionId: null,
    scope: null,
    tokenType: null,
    idToken: null,
    macAlgorithm: null,
    macKey: null,
    code: null,
    snapshotUser: false,
    oauthToken: null,
    oauthTokenSecret: null,
    userId: null,
    screenName: null,
    oauthCallbackConfirmed: null,
    username: null,
    corpId: null,
  };
}

/** 对应 JustAuth AuthUser 中保存到社交用户的项。含令牌，不要写进日志。 */
export interface AuthUser {
  /** 平台用户标识（openid），平台没给时为空串，service 按 Java 报「未获取到用户标识」。 */
  uuid: string;
  /** 为 null 表示平台没给（保存时不更新）；小程序为空串。 */
  nickname: string | null;
  avatar: string | null;
  token: AuthToken;
  /** 平台返回的用户数据（parseJson 的结果，数字保留原文）；小程序为 undefined，保存为 null。 */
  rawUserInfo: unknown;
}
