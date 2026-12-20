/**
 * 社交平台客户端：授权地址、授权码登录与平台请求，按 Go provider/client.go、request.go 移植。
 *
 * 服务端请求用 node:http / node:https 与本模块自己的 Agent：不读 HTTP(S)_PROXY（Java 的 JustAuth HTTP 客户端默认
 * 不走代理，请求里的密钥与授权码不经过代理；Node 的 NODE_USE_ENV_PROXY 只作用于全局 Agent），不跟随重定向，连接 10 秒、
 * 整体 30 秒超时，响应体上限 8 MiB。测试开关 baseOverride 把请求改发到本机地址，路径与查询串不变，Host 头保留平台域名。
 */
import http from 'node:http';
import https from 'node:https';

import { getLogger } from '../../../framework/config/logger.js';
import { isJsonObject, isRawNumber, type JsonObject, marshal, parseJson, tokenJson } from './json.js';
import type { StateStore } from './state.js';
import {
  type AuthToken,
  AuthError,
  AuthorizeUnsupportedError,
  AuthStatus,
  type AuthUser,
  type Credentials,
  credentialsComplete,
  emptyToken,
  failure,
  goTrimSpace,
  ignoreCheckRedirectUri,
  ignoreCheckState,
  type Source,
  sourceOf,
  statusError,
} from './types.js';

const logger = getLogger('social');

/** 平台错误码的最大长度。 */
const PLATFORM_CODE_MAX_CHARS = 64;

/** 单个响应体读取上限。 */
export const MAX_RESPONSE_BYTES = 8 << 20;

/** 登录回传 state 的长度上限（字节）。超过时不查缓存，按 Illegal state 处理（Java 无此上限，但同样查不到）。 */
const MAX_STATE_BYTES = 128;

const CONNECT_TIMEOUT_MS = 10_000;
const TOTAL_TIMEOUT_MS = 30_000;

/** 平台请求的 HTTP 应答：状态码与响应体。 */
export interface HttpResponse {
  status: number;
  body: Buffer;
}

/** 平台请求。url 为实际发送的地址，host 为 Host 头（平台域名）。 */
export interface HttpRequest {
  method: 'GET' | 'POST';
  url: string;
  host: string;
  headers: ReadonlyArray<readonly [string, string]>;
  body: Buffer | null;
}

/** 发送平台请求；测试可替换。失败时抛错（见 describe 的分类），响应超限抛 ResponseTooLargeError。 */
export type HttpTransport = (request: HttpRequest) => Promise<HttpResponse>;

class ResponseTooLargeError extends Error {
  constructor() {
    super('响应体过大');
    this.name = 'ResponseTooLargeError';
  }
}

class RequestTimeoutError extends Error {
  constructor() {
    super('请求超时');
    this.name = 'RequestTimeoutError';
  }
}

const httpAgent = new http.Agent({ keepAlive: true, maxSockets: 16, maxFreeSockets: 16 });
const httpsAgent = new https.Agent({ keepAlive: true, maxSockets: 16, maxFreeSockets: 16 });

/** 生产用的发送：连接 10 秒、整体 30 秒超时，不跟随重定向，响应体不超过 MAX_RESPONSE_BYTES。 */
export const nodeTransport: HttpTransport = (request) =>
  new Promise<HttpResponse>((resolve, reject) => {
    const target = new URL(request.url);
    const secure = target.protocol === 'https:';
    const headers: Record<string, string> = { Host: request.host };
    for (const [name, value] of request.headers) {
      headers[name] = value;
    }
    if (request.body !== null) {
      headers['Content-Length'] = String(request.body.length);
    }
    let settled = false;
    const timers: { connect?: NodeJS.Timeout; total?: NodeJS.Timeout } = {};
    const finish = (error: Error | null, response?: HttpResponse): void => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timers.total);
      clearTimeout(timers.connect);
      if (error === null && response !== undefined) {
        resolve(response);
      } else {
        reject(error ?? new Error('请求失败'));
      }
    };
    const options: https.RequestOptions = {
      method: request.method,
      agent: secure ? httpsAgent : httpAgent,
      headers,
      // SNI 不带端口（华为云短信的 Host 头是「域名:443」）
      ...(secure ? { servername: request.host.replace(/:\d+$/, '') } : {}),
    };
    const req = (secure ? https : http).request(target, options, (res) => {
      clearTimeout(timers.connect);
      const chunks: Buffer[] = [];
      let length = 0;
      res.on('data', (chunk: Buffer) => {
        length += chunk.length;
        if (length > MAX_RESPONSE_BYTES) {
          req.destroy();
          finish(new ResponseTooLargeError());
          return;
        }
        chunks.push(chunk);
      });
      res.on('end', () => finish(null, { status: res.statusCode ?? 0, body: Buffer.concat(chunks) }));
      res.on('error', (error) => finish(error));
      res.on('close', () => {
        if (!res.complete) {
          finish(Object.assign(new Error('连接被关闭'), { code: 'ECONNRESET' }));
        }
      });
    });
    timers.total = setTimeout(() => {
      req.destroy();
      finish(new RequestTimeoutError());
    }, TOTAL_TIMEOUT_MS);
    req.on('socket', (socket) => {
      if (socket.connecting) {
        timers.connect = setTimeout(() => {
          req.destroy();
          finish(new RequestTimeoutError());
        }, CONNECT_TIMEOUT_MS);
        socket.once(secure ? 'secureConnect' : 'connect', () => clearTimeout(timers.connect));
      }
    });
    req.on('error', (error) => finish(error));
    req.end(request.body ?? undefined);
  });

const CERT_ERROR_CODES = new Set([
  'UNABLE_TO_VERIFY_LEAF_SIGNATURE',
  'UNABLE_TO_GET_ISSUER_CERT',
  'UNABLE_TO_GET_ISSUER_CERT_LOCALLY',
  'DEPTH_ZERO_SELF_SIGNED_CERT',
  'SELF_SIGNED_CERT_IN_CHAIN',
  'ERR_TLS_CERT_ALTNAME_INVALID',
]);

/**
 * 网络错误的固定分类，只用于运行日志。不输出底层错误文本：其中可能有请求地址（查询串含密钥、令牌与授权码）、本端与
 * 远端地址，或平台可控的内容。
 */
export function describe(error: unknown): string {
  if (error instanceof ResponseTooLargeError) {
    return '响应体超过上限';
  }
  if (error instanceof RequestTimeoutError) {
    return '超时';
  }
  const code = typeof error === 'object' && error !== null && 'code' in error ? String((error as { code: unknown }).code) : '';
  if (code === 'ETIMEDOUT') {
    return '超时';
  }
  if (code === 'ENOTFOUND' || code === 'EAI_AGAIN') {
    return '域名解析失败';
  }
  if (code === 'ECONNREFUSED') {
    return '连接被拒绝';
  }
  if (code === 'ECONNRESET' || code === 'EPIPE' || code === 'ECONNABORTED') {
    return '连接被关闭';
  }
  if (code.startsWith('CERT_') || CERT_ERROR_CODES.has(code)) {
    return '证书校验失败';
  }
  if (code.startsWith('ERR_SSL_') || code === 'EPROTO') {
    return 'TLS 握手失败';
  }
  if (code !== '' && /^E[A-Z]+$/.test(code)) {
    return `网络错误（${code}）`;
  }
  return '请求失败';
}

/** 生成授权地址的参数。 */
export interface AuthorizeRequest {
  source: Source;
  credentials: Credentials;
  /** 回调地址，按 JustAuth 原样拼接（公众号编码）。 */
  redirectUri: string;
  /** 随机 state（Java 为去掉连字符的 UUID）。 */
  state: string;
  /** 写入 state 缓存的值，登录时须一致：「租户:用户类型:平台:社交客户端编号」。 */
  binding: string;
}

/** 授权码登录的参数。 */
export interface LoginRequest {
  source: Source;
  credentials: Credentials;
  /** 管理端登录、绑定不传（同 Java），Gitee、开放平台、QQ、微博因此报 Illegal redirect uri。 */
  redirectUri: string;
  code: string;
  state: string;
  /** 与生成授权地址时写入 state 缓存的值比较。 */
  binding: string;
}

export interface SocialClientOptions {
  /** 发送平台请求，默认 nodeTransport。 */
  transport?: HttpTransport;
  /** 测试用：所有请求改发到该地址（如 http://127.0.0.1:8080），路径与查询串不变，Host 头保留平台域名。 */
  baseOverride?: string;
  /** 授权 state 存储。 */
  state: StateStore;
}

/** JustAuth 构造器：AuthChecker.isSupportedAuth 与 checkConfig，失败抛 AuthError。 */
export function check(source: Source, credentials: Credentials, redirectUri: string): void {
  let supported = credentials.clientId !== '' && credentials.clientSecret !== '';
  if (supported && source === 'WECHAT_ENTERPRISE') {
    supported = credentials.agentId !== '';
  }
  if (!supported) {
    throw statusError(AuthStatus.PARAMETER_INCOMPLETE, 'Parameter incomplete', source);
  }
  if (!ignoreCheckRedirectUri(source)) {
    const httpLike = ['http://', 'https://', 'http%3A%2F%2F', 'https%3A%2F%2F'].some((prefix) => redirectUri.startsWith(prefix));
    if (!httpLike) {
      throw statusError(AuthStatus.ILLEGAL_REDIRECT_URI, 'Illegal redirect uri', source);
    }
  }
}

/** 一次授权请求，对应 Java buildAuthRequest 得到的 JustAuth AuthRequest：已绑定平台、凭据与回调地址。含密钥，不要写进日志。 */
export class SocialRequest {
  constructor(
    private readonly client: SocialClient,
    readonly source: Source,
    private readonly credentials: Credentials,
    private readonly redirectUri: string,
  ) {}

  /** 生成授权地址并把 state 写入缓存。小程序抛 AuthorizeUnsupportedError，Redis 故障抛其它错误（系统异常）。 */
  authorizeUrl(state: string, binding: string): Promise<string> {
    return this.client.authorizeUrl({
      source: this.source,
      credentials: this.credentials,
      redirectUri: this.redirectUri,
      state,
      binding,
    });
  }

  /** 授权码登录。授权失败抛 AuthError，Redis 故障等其它错误按系统异常处理。 */
  login(code: string, state: string, binding: string): Promise<AuthUser> {
    return this.client.login({
      source: this.source,
      credentials: this.credentials,
      redirectUri: this.redirectUri,
      code,
      state,
      binding,
    });
  }
}

/** 社交平台客户端。 */
export class SocialClient {
  private readonly transport: HttpTransport;
  private readonly base: string;
  private readonly state: StateStore;

  constructor(options: SocialClientOptions) {
    this.transport = options.transport ?? nodeTransport;
    this.base = (options.baseOverride ?? '').replace(/\/+$/, '');
    this.state = options.state;
  }

  /**
   * Java buildAuthRequest 中凭据与回调地址的校验：平台类型未知报「社交平台未开启」，凭据不完整报「社交平台未配置」，支付宝
   * 小程序报「暂不支持支付宝小程序授权」，再按 JustAuth 构造器检查（参数不全、回调地址不合法）。失败都抛 AuthError。
   * redirectUri 为 null 表示管理端登录、绑定不传回调地址。
   */
  newRequest(socialType: number, credentials: Credentials, redirectUri: string | null): SocialRequest {
    const source = sourceOf(socialType);
    if (source === null) {
      throw new AuthError(AuthStatus.FAILURE, '社交平台未开启');
    }
    if (!credentialsComplete(credentials, source)) {
      throw new AuthError(AuthStatus.FAILURE, '社交平台未配置');
    }
    if (source === 'ALIPAY') {
      throw new AuthError(AuthStatus.FAILURE, '暂不支持支付宝小程序授权');
    }
    const redirect = redirectUri ?? '';
    check(source, credentials, redirect);
    return new SocialRequest(this, source, credentials, redirect);
  }

  /** 生成授权地址并把 state 写入缓存。构造检查失败抛 AuthError；小程序、支付宝抛 AuthorizeUnsupportedError（不写缓存）。 */
  async authorizeUrl(req: AuthorizeRequest): Promise<string> {
    check(req.source, req.credentials, req.redirectUri);
    const { credentials, redirectUri: redirect, state } = req;
    const clientId = formEncode(credentials.clientId);
    let url: string;
    switch (req.source) {
      case 'WECHAT_MINI_PROGRAM':
      case 'ALIPAY':
        throw new AuthorizeUnsupportedError();
      case 'GITEE':
        url = defaultAuthorize('https://gitee.com/oauth/authorize', clientId, redirect, state, 'user_info');
        break;
      case 'QQ':
        url = defaultAuthorize('https://graph.qq.com/oauth2.0/authorize', clientId, redirect, state, 'get_user_info');
        break;
      case 'WEIBO':
        url = defaultAuthorize('https://api.weibo.com/oauth2/authorize', clientId, redirect, state, 'all');
        break;
      case 'DINGTALK_V2':
        url = buildUrl('https://login.dingtalk.com/oauth2/challenge.htm', [
          ['response_type', 'code'],
          ['client_id', clientId],
          ['scope', 'openid'],
          ['redirect_uri', redirect],
          ['prompt', 'consent'],
          ['org_type', ''],
          ['corpId', ''],
          ['exclusiveLogin', 'false'],
          ['exclusiveCorpId', ''],
          ['state', state],
        ]);
        break;
      case 'WECHAT_ENTERPRISE':
        url = buildUrl('https://open.work.weixin.qq.com/wwopen/sso/qrConnect', [
          ['appid', clientId],
          ['agentid', formEncode(credentials.agentId)],
          ['redirect_uri', redirect],
          ['state', state],
          ['lang', 'zh'],
        ]);
        break;
      case 'WECHAT_OPEN':
        url = buildUrl('https://open.weixin.qq.com/connect/qrconnect', [
          ['response_type', 'code'],
          ['appid', clientId],
          ['redirect_uri', redirect],
          ['scope', 'snsapi_login'],
          ['state', state],
        ]);
        break;
      case 'WECHAT_MP':
        url = buildUrl('https://open.weixin.qq.com/connect/oauth2/authorize', [
          ['appid', clientId],
          ['redirect_uri', justAuthEncode(redirect)],
          ['response_type', 'code'],
          ['scope', 'snsapi_userinfo'],
          ['state', `${state}#wechat_redirect`],
        ]);
        break;
    }
    await this.state.save(state, req.binding);
    return url;
  }

  /**
   * JustAuth login：构造检查 → 校验 code → 校验 state（未忽略时）→ 换取令牌 → 获取用户。授权失败抛 AuthError；Redis 故障
   * 等其它错误按系统异常处理。state 的值等于 binding 时原子删除并通过，不等时不删除、不通过。
   */
  async login(req: LoginRequest): Promise<AuthUser> {
    const { source } = req;
    check(source, req.credentials, req.redirectUri);
    if (req.code === '') {
      throw statusError(AuthStatus.ILLEGAL_CODE, 'Illegal code', source);
    }
    if (!ignoreCheckState(source)) {
      // 服务端签发的 state 为 32 位十六进制，空值或超长的输入直接判非法，不查缓存
      let ok = false;
      if (req.state !== '' && Buffer.byteLength(req.state, 'utf8') <= MAX_STATE_BYTES) {
        ok = await this.state.consume(req.state, req.binding);
      }
      if (!ok) {
        throw statusError(AuthStatus.ILLEGAL_STATE, 'Illegal state', source);
      }
    }
    switch (source) {
      case 'DINGTALK_V2':
        return this.dingTalkLogin(req);
      case 'WECHAT_ENTERPRISE':
        return this.weComLogin(req);
      case 'WECHAT_MP':
        return this.weChatMpLogin(req);
      case 'WECHAT_MINI_PROGRAM':
        return this.weChatMiniLogin(req);
      default:
        // 构造时已因回调地址为空失败；回调地址非空时（仅授权地址接口）不会走到这里
        throw failure('暂不支持该平台的授权码登录', source);
    }
  }

  // ---------- 钉钉（新版） ----------

  private async dingTalkLogin(req: LoginRequest): Promise<AuthUser> {
    const host = 'api.dingtalk.com';
    const { source } = req;
    const body = marshal({
      grantType: 'authorization_code',
      clientId: req.credentials.clientId,
      clientSecret: req.credentials.clientSecret,
      code: req.code,
    });
    const object = await this.send(source, 'POST', host, '/v1.0/oauth2/userAccessToken', [], body);
    if (!('accessToken' in object)) {
      throw failure(platformError(getString(object, 'code')), source);
    }
    const token: AuthToken = {
      ...emptyToken(),
      accessToken: getString(object, 'accessToken'),
      refreshToken: getString(object, 'refreshToken'),
      expireIn: getInt(object, 'expireIn'),
      corpId: getString(object, 'corpId'),
    };
    const user = await this.send(source, 'GET', host, '/v1.0/contact/users/me', [['x-acs-dingtalk-access-token', token.accessToken ?? '']], null);
    token.openId = getString(user, 'openId');
    token.unionId = getString(user, 'unionId');
    return {
      uuid: getString(user, 'unionId') ?? '',
      nickname: getString(user, 'nick'),
      avatar: getString(user, 'avatarUrl'),
      token,
      rawUserInfo: user,
    };
  }

  // ---------- 企业微信（扫码） ----------

  private async weComLogin(req: LoginRequest): Promise<AuthUser> {
    const host = 'qyapi.weixin.qq.com';
    const { source } = req;
    const get = async (path: string, params: Array<[string, string]>): Promise<JsonObject> => {
      const object = await this.send(source, 'GET', host, query(path, params), [], null);
      weComCheck(object, source);
      return object;
    };
    const object = await get('/cgi-bin/gettoken', [
      ['corpid', req.credentials.clientId],
      ['corpsecret', req.credentials.clientSecret],
    ]);
    const token: AuthToken = {
      ...emptyToken(),
      accessToken: getString(object, 'access_token'),
      expireIn: getInt(object, 'expires_in'),
      code: req.code,
    };
    const accessToken = token.accessToken ?? '';
    const info = await get('/cgi-bin/user/getuserinfo', [
      ['access_token', accessToken],
      ['code', req.code],
    ]);
    if (!('UserId' in info)) {
      throw statusError(AuthStatus.UNIDENTIFIED_PLATFORM, 'Unidentified platform', source);
    }
    const userId = getString(info, 'UserId') ?? '';
    const userTicket = getString(info, 'user_ticket') ?? '';
    const detail = await get('/cgi-bin/user/get', [
      ['access_token', accessToken],
      ['userid', userId],
    ]);
    if (userTicket !== '') {
      const sensitive = await this.send(
        source,
        'POST',
        host,
        query('/cgi-bin/auth/getuserdetail', [['access_token', accessToken]]),
        [],
        marshal({ user_ticket: userTicket }),
      );
      weComCheck(sensitive, source);
      Object.assign(detail, sensitive);
    }
    return {
      uuid: userId,
      nickname: getString(detail, 'alias'),
      avatar: getString(detail, 'avatar'),
      token,
      rawUserInfo: detail,
    };
  }

  // ---------- 微信公众号 ----------

  private async weChatMpLogin(req: LoginRequest): Promise<AuthUser> {
    const host = 'api.weixin.qq.com';
    const { source } = req;
    const object = await this.send(
      source,
      'GET',
      host,
      query('/sns/oauth2/access_token', [
        ['appid', req.credentials.clientId],
        ['secret', req.credentials.clientSecret],
        ['code', req.code],
        ['grant_type', 'authorization_code'],
      ]),
      [],
      null,
    );
    weChatMpCheck(object);
    const token: AuthToken = {
      ...emptyToken(),
      accessToken: getString(object, 'access_token'),
      refreshToken: getString(object, 'refresh_token'),
      expireIn: getInt(object, 'expires_in'),
      openId: getString(object, 'openid'),
      scope: getString(object, 'scope'),
      snapshotUser: getInt(object, 'is_snapshotuser') === 1,
    };
    const openId = token.openId ?? '';
    const scope = token.scope ?? '';
    if (scope !== '' && !scope.includes('snsapi_userinfo')) {
      // snsapi_base：不取用户信息。fastjson 序列化令牌：不输出 null，键按字母排序（保存时排序）
      const raw = parseJson(tokenJson(token)) as JsonObject;
      for (const key of Object.keys(raw)) {
        if (raw[key] === null) {
          delete raw[key];
        }
      }
      return { uuid: openId, nickname: null, avatar: null, token, rawUserInfo: raw };
    }
    const user = await this.send(
      source,
      'GET',
      host,
      query('/sns/userinfo', [
        ['access_token', token.accessToken ?? ''],
        ['openid', openId],
        ['lang', 'zh_CN'],
      ]),
      [],
      null,
    );
    weChatMpCheck(user);
    if ('unionid' in user) {
      token.unionId = getString(user, 'unionid');
    }
    return {
      uuid: openId,
      nickname: getString(user, 'nickname'),
      avatar: getString(user, 'headimgurl'),
      token,
      rawUserInfo: user,
    };
  }

  // ---------- 微信小程序 ----------

  private async weChatMiniLogin(req: LoginRequest): Promise<AuthUser> {
    const object = await this.send(
      req.source,
      'GET',
      'api.weixin.qq.com',
      query('/sns/jscode2session', [
        ['appid', req.credentials.clientId],
        ['secret', req.credentials.clientSecret],
        ['js_code', req.code],
        ['grant_type', 'authorization_code'],
      ]),
      [],
      null,
    );
    const errcode = getInt(object, 'errcode');
    if (errcode !== 0) {
      throw new AuthError(errcode, platformError(String(errcode)));
    }
    const openId = getString(object, 'openid');
    return {
      uuid: openId ?? '',
      nickname: '',
      avatar: '',
      token: {
        ...emptyToken(),
        openId,
        unionId: getString(object, 'unionid'),
        accessToken: getString(object, 'session_key'),
      },
      rawUserInfo: undefined,
    };
  }

  // ---------- HTTP ----------

  /**
   * 请求平台并解析为 JSON 对象。与 JustAuth（simple-http 只取响应体）一样不看 HTTP 状态码：非 2xx 的 JSON 响应照常按平台
   * 错误码处理，非 JSON（含 3xx、HTML 错误页）为「社交平台响应不是合法的 JSON」。网络错误、超长与非 JSON 响应只给本地
   * 文案，运行日志只记固定分类、状态码与长度，不记请求地址、响应原文与底层错误文本。
   */
  private async send(
    source: Source,
    method: 'GET' | 'POST',
    host: string,
    pathAndQuery: string,
    headers: ReadonlyArray<readonly [string, string]>,
    body: string | null,
  ): Promise<JsonObject> {
    const url = this.base === '' ? `https://${host}${pathAndQuery}` : this.base + pathAndQuery;
    const allHeaders: Array<readonly [string, string]> = [...headers];
    if (body !== null) {
      allHeaders.push(['Content-Type', 'application/json']);
    }
    let response: HttpResponse;
    try {
      response = await this.transport({ method, url, host, headers: allHeaders, body: body === null ? null : Buffer.from(body, 'utf8') });
    } catch (error) {
      logger.warn({ source, error: describe(error) }, '[social] 请求社交平台失败');
      if (error instanceof ResponseTooLargeError) {
        throw failure('社交平台响应过大', source);
      }
      throw failure('请求社交平台失败', source);
    }
    const { status } = response;
    let value: unknown;
    try {
      // Go 解码 []byte：不合法的 UTF-8 换成 U+FFFD（TextDecoder 默认同样替换）
      value = parseJson(new TextDecoder('utf-8', { ignoreBOM: true }).decode(response.body));
    } catch {
      value = undefined;
    }
    if (!isJsonObject(value)) {
      logger.warn({ source, status, length: response.body.length }, '[social] 社交平台的响应不是 JSON 对象');
      throw failure('社交平台响应不是合法的 JSON', source);
    }
    if (status < 200 || status > 299) {
      logger.warn({ source, status }, '[social] 社交平台返回非 2xx 状态');
    }
    return value;
  }
}

/** AbstractAuthWeChatEnterpriseRequest#checkResponse：errcode 非 0 时失败。 */
function weComCheck(object: JsonObject, source: Source): void {
  const errcode = getInt(object, 'errcode');
  if ('errcode' in object && errcode !== 0) {
    throw failure(platformError(String(errcode)), source);
  }
}

/** AuthWeChatMpRequest#checkResponse：只要有 errcode 就失败（包括 0），错误码取平台的，文案为本地文案，无后缀。 */
function weChatMpCheck(object: JsonObject): void {
  if ('errcode' in object) {
    const errcode = getInt(object, 'errcode');
    throw new AuthError(errcode, platformError(String(errcode)));
  }
}

// ---------- 辅助 ----------

const HEX = '0123456789ABCDEF';

/** 按 application/x-www-form-urlencoded 编码（UTF-8 字节）：字母数字与 *-._ 保留，空格为 +。 */
export function formEncode(value: string): string {
  let result = '';
  for (const byte of Buffer.from(value, 'utf8')) {
    const ch = String.fromCharCode(byte);
    if (/[a-zA-Z0-9*\-._]/.test(ch)) {
      result += ch;
    } else if (byte === 0x20) {
      result += '+';
    } else {
      result += `%${HEX[byte >> 4]}${HEX[byte & 15]}`;
    }
  }
  return result;
}

/**
 * JustAuth 1.16.7 GlobalAuthUtils#urlEncode：URLEncoder.encode(UTF-8) 后把 + 换成 %20、* 换成 %2A（它另把 ~、/ 换成
 * %7E、%2F，URLEncoder 已经编码过这两个）。只有公众号授权地址的 redirect_uri 用它。
 */
export function justAuthEncode(value: string): string {
  return formEncode(value).replaceAll('+', '%20').replaceAll('*', '%2A');
}

/** 服务端请求的查询串（编码）。 */
function query(path: string, params: ReadonlyArray<readonly [string, string]>): string {
  return `${path}?${params.map(([key, value]) => `${formEncode(key)}=${formEncode(value)}`).join('&')}`;
}

/** JustAuth UrlBuilder#build()：按添加顺序拼接，空值输出为 key=，不编码。 */
function buildUrl(base: string, params: ReadonlyArray<readonly [string, string]>): string {
  const sep = base.includes('?') ? '&' : '?';
  return base + sep + params.map(([key, value]) => `${key}=${value}`).join('&');
}

/** AuthDefaultRequest#authorize 加 scope。 */
function defaultAuthorize(base: string, clientId: string, redirect: string, state: string, scope: string): string {
  return buildUrl(
    buildUrl(base, [
      ['response_type', 'code'],
      ['client_id', clientId],
      ['redirect_uri', redirect],
      ['state', state],
    ]),
    [['scope', scope]],
  );
}

/** fastjson getString：字符串原样，其它标量转文本，null、缺失为 null。 */
export function getString(object: JsonObject, key: string): string | null {
  const value = object[key];
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'boolean') {
    return value ? 'true' : 'false';
  }
  if (isRawNumber(value)) {
    return value.rawJSON;
  }
  return marshal(value);
}

const INT64_MAX = (1n << 63n) - 1n;
const INT64_MIN = -(1n << 63n);

/**
 * fastjson getIntValue（同 Go getInt）：整数取值后截成 32 位，带小数或超出 64 位的按浮点取整数部分（饱和到 64 位后
 * 截成 32 位，溢出为无穷时为 0），数字文本按十进制 32 位解析，其它为 0。
 */
export function getInt(object: JsonObject, key: string): number {
  const value = object[key];
  if (isRawNumber(value)) {
    const text = value.rawJSON;
    if (/^-?\d+$/.test(text)) {
      const wide = BigInt(text);
      if (wide >= INT64_MIN && wide <= INT64_MAX) {
        return Number(BigInt.asIntN(32, wide));
      }
    }
    const f = Number(text);
    if (!Number.isFinite(f)) {
      return 0;
    }
    let wide: bigint;
    if (f >= 2 ** 63) {
      wide = INT64_MAX;
    } else if (f <= -(2 ** 63)) {
      wide = INT64_MIN;
    } else {
      wide = BigInt(Math.trunc(f));
    }
    return Number(BigInt.asIntN(32, wide));
  }
  if (typeof value === 'string') {
    const text = goTrimSpace(value);
    if (!/^[+-]?\d+$/.test(text)) {
      return 0;
    }
    const parsed = BigInt(text);
    if (parsed < -2147483648n || parsed > 2147483647n) {
      return 0;
    }
    return Number(parsed);
  }
  return 0;
}

/**
 * 平台返回的错误：只给本地文案与平台错误码，不带平台的 message/errmsg 原文（其中有 hint、调用方 IP、请求编号等）。
 * 错误码只保留由字母、数字与 . _ - 组成且不超过 64 的。
 */
export function platformError(code: string | null): string {
  if (code !== null && code !== '' && code.length <= PLATFORM_CODE_MAX_CHARS && /^[a-zA-Z0-9._-]+$/.test(code)) {
    return `社交平台返回错误（错误码 ${code}）`;
  }
  return '社交平台返回错误';
}
