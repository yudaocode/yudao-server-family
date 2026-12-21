/**
 * OAuth2 开放接口用的工具：OAuth2Utils（scope 拆分与拼接、重定向地址）、HttpUtils#obtainBasicAuthorization、
 * HttpUtils#append（Spring UriComponentsBuilder 的行为）与 hutool CollUtil#containsAll。
 *
 * HttpUtils#append 只移植常见的写法（http/https 与自定义协议的层级 URI，已编码或含空格、非 ASCII 的地址），
 * 不支持不透明 URI（`mailto:x`）与 `{变量}` 模板，遇到时按系统异常。
 */
import { toStringListOrNull } from '../../framework/db/columns.js';
import { SystemError } from '../../framework/common/exception/service-exception.js';
import { AUTHORIZATION_BEARER } from '../../framework/security/login-user.js';
import { hasText } from '../../framework/common/util/string/string.js';

/** 返回给调用方的令牌类型：`SecurityFrameworkUtils.AUTHORIZATION_BEARER.toLowerCase()`。 */
export const TOKEN_TYPE_BEARER = AUTHORIZATION_BEARER.toLowerCase();

/**
 * OAuth2Utils#buildScopes：`StrUtil.split(scope, ' ')`（hutool：不去空白、不去空项）。null 得到空列表，
 * 空串得到 `[""]`，`a  b` 得到 `["a", "", "b"]`。
 */
export function buildScopes(scope: string | null): string[] {
  return scope === null ? [] : scope.split(' ');
}

/** 令牌行、授权码行的 scopes 列（JacksonTypeHandler 的 JSON 数组文本）读成列表；NULL 与空白为 null，成员可为 null。 */
export function parseScopes(text: string | null): Array<string | null> | null {
  return toStringListOrNull(text);
}

/** OAuth2Utils#buildScopeStr：`CollUtil.join(scopes, " ")`，null 得到 null。 */
export function buildScopeStr(scopes: ReadonlyArray<string | null> | null): string | null {
  return scopes === null ? null : scopes.map((item) => String(item)).join(' ');
}

/** OAuth2Utils#getExpiresIn：到过期时间的秒数，向零取整（ChronoUnit.SECONDS.between）。 */
export function getExpiresIn(expiresTime: Date, now: Date = new Date()): bigint {
  return BigInt(Math.trunc((expiresTime.getTime() - now.getTime()) / 1000));
}

/** hutool CollUtil#containsAll(coll1, coll2)：coll1 为空时看 coll2 是否也为空，coll2 为空时为 true，否则 coll2 是 coll1 的子集。 */
export function containsAll(coll1: ReadonlyArray<string | null> | null, coll2: ReadonlyArray<string | null> | null): boolean {
  if (coll1 === null || coll1.length === 0) {
    return coll2 === null || coll2.length === 0;
  }
  if (coll2 === null || coll2.length === 0) {
    return true;
  }
  const set = new Set(coll1);
  return coll2.every((item) => set.has(item));
}

/** hutool CollUtil#contains：集合为空时为 false。 */
export function collContains(coll: ReadonlyArray<string | null> | null, value: string): boolean {
  return coll !== null && coll.length > 0 && coll.includes(value);
}

// ---------- HttpUtils#obtainBasicAuthorization ----------

/** hutool Base64.decodeStr：忽略字母表以外的字符，同时接受标准与 URL 安全字母表，按 UTF-8 转成字符串。 */
function decodeBase64Str(text: string): string {
  const cleaned = text.replace(/[^A-Za-z0-9+/_=-]/g, '').replaceAll('-', '+').replaceAll('_', '/');
  return Buffer.from(cleaned, 'base64').toString('utf8');
}

/**
 * HttpUtils#obtainBasicAuthorization：先取 Authorization 请求头里最后一个 `Basic ` 之后的部分（有可见字符时按 Base64 解码，
 * 第一个冒号前为 client_id、后为 client_secret，没有冒号时整段是 client_id、secret 为空串），否则取 client_id、client_secret
 * 请求参数（Servlet getParameter，第一个值）；两者都非空时返回，否则 null。
 */
export function obtainBasicAuthorization(
  authorization: string | null,
  parameter: (name: string) => string | null,
): [string, string] | null {
  let clientId: string | null;
  let clientSecret: string | null;
  const index = authorization === null ? -1 : authorization.lastIndexOf('Basic ');
  const encoded = authorization === null ? null : index < 0 ? '' : authorization.slice(index + 'Basic '.length);
  if (hasText(encoded)) {
    const decoded = decodeBase64Str(encoded);
    const colon = decoded.indexOf(':');
    // hutool subBefore(str, ":", false)：没有冒号返回原串，冒号在开头返回空串；subAfter：没有冒号或冒号在末尾返回空串
    clientId = colon < 0 ? decoded : decoded.slice(0, colon);
    clientSecret = colon < 0 || colon === decoded.length - 1 ? '' : decoded.slice(colon + 1);
  } else {
    clientId = parameter('client_id');
    clientSecret = parameter('client_secret');
  }
  if (clientId !== null && clientId !== '' && clientSecret !== null && clientSecret !== '') {
    return [clientId, clientSecret];
  }
  return null;
}

// ---------- HttpUtils#append（Spring UriComponentsBuilder） ----------

const HEX = '0123456789ABCDEF';

const isAlpha = (c: number): boolean => (c >= 0x41 && c <= 0x5a) || (c >= 0x61 && c <= 0x7a);
const isDigit = (c: number): boolean => c >= 0x30 && c <= 0x39;
const isUnreserved = (c: number): boolean => isAlpha(c) || isDigit(c) || c === 0x2d || c === 0x2e || c === 0x5f || c === 0x7e;
const isSubDelimiter = (c: number): boolean => "!$&'()*+,;=".includes(String.fromCharCode(c));
const isPchar = (c: number): boolean => isUnreserved(c) || isSubDelimiter(c) || c === 0x3a || c === 0x40;

type Allowed = (c: number) => boolean;

/** HierarchicalUriComponents.Type 各部分允许不编码的字符。 */
const ALLOWED: Readonly<Record<'scheme' | 'userInfo' | 'host' | 'path' | 'queryParam' | 'fragment', Allowed>> = {
  scheme: (c) => isAlpha(c) || isDigit(c) || c === 0x2b || c === 0x2d || c === 0x2e,
  userInfo: (c) => isUnreserved(c) || isSubDelimiter(c) || c === 0x3a,
  host: (c) => isUnreserved(c) || isSubDelimiter(c),
  path: (c) => isPchar(c) || c === 0x2f,
  queryParam: (c) => c !== 0x3d && c !== 0x26 && (isPchar(c) || c === 0x2f || c === 0x3f),
  fragment: (c) => isPchar(c) || c === 0x2f || c === 0x3f,
};

/** HierarchicalUriComponents#encodeUriComponent：按 UTF-8 字节，不在允许集里的写成 `%XX`（大写）。 */
function encodeComponent(text: string, allowed: Allowed): string {
  let out = '';
  for (const byte of Buffer.from(text, 'utf8')) {
    out += allowed(byte) ? String.fromCharCode(byte) : `%${HEX[byte >> 4]}${HEX[byte & 0xf]}`;
  }
  return out;
}

/** HierarchicalUriComponents#verifyUriComponent：`%` 后必须是两位十六进制，其余字符必须在允许集里。 */
function isValidEncoded(text: string, allowed: Allowed): boolean {
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i);
    if (ch === 0x25) {
      if (i + 2 < text.length && /^[0-9a-fA-F]{2}$/.test(text.slice(i + 1, i + 3))) {
        i += 2;
        continue;
      }
      return false;
    }
    if (!allowed(ch)) {
      return false;
    }
  }
  return true;
}

/** java.net.URI 多参数构造器的引用规则：`%` 一律引用，ASCII 里不在允许集的引用，非 ASCII 只引用空白与控制字符。 */
function quoteForUri(text: string, allowedAscii: string): string {
  let out = '';
  for (const ch of text) {
    const code = ch.codePointAt(0) ?? 0;
    const ascii = code < 0x80;
    const keep = ascii
      ? ch !== '%' && (/[A-Za-z0-9]/.test(ch) || "-_.!~*'()".includes(ch) || allowedAscii.includes(ch))
      : !/[\p{Zs}\p{Zl}\p{Zp}\u0080-\u009f]/u.test(ch);
    out += keep ? ch : encodeComponent(ch, () => false);
  }
  return out;
}

const URI_PATTERN =
  /^(([^:/?#\\]+):)?(\/\/(([^@[/?#]*)@)?(\[[0-9a-fA-F:.]*[%\p{L}\p{N}]*\]|[^[/?#:]*)(:(\{[^}]+\}?|[^/?#]*))?)?([^?#]*)(\?([^#]*))?(#(.*))?$/su;
const QUERY_PARAM_PATTERN = /([^&=]+)(=?)([^&]+)?/g;

/** UriComponentsBuilder 里的 URI 各部分；查询参数按名字分组（LinkedMultiValueMap），值为 null 表示没有等号。 */
interface UriBuilder {
  scheme: string | null;
  userInfo: string | null;
  host: string | null;
  port: string | null;
  path: string;
  query: Map<string, Array<string | null>>;
  fragment: string | null;
}

function addQuery(builder: UriBuilder, query: string | null): void {
  if (query === null) {
    builder.query.clear();
    return;
  }
  for (const match of query.matchAll(QUERY_PARAM_PATTERN)) {
    const [, name = '', eq = '', value] = match;
    const values = builder.query.get(name) ?? [];
    values.push(value !== undefined ? value : eq !== '' ? '' : null);
    builder.query.set(name, values);
  }
}

/** UriComponentsBuilder#fromUriString。 */
function fromUriString(uri: string): UriBuilder {
  const match = URI_PATTERN.exec(uri);
  if (match === null) {
    throw new SystemError(`[${uri}] is not a valid URI`);
  }
  const scheme = match[2];
  const host = match[6];
  const fragment = match[13];
  if (scheme !== undefined && scheme !== '' && !uri.slice(scheme.length).startsWith(':/')) {
    throw new SystemError(`不支持不透明的重定向地址：${uri}`);
  }
  if (scheme !== undefined && scheme.startsWith('http') && (host === undefined || host === '')) {
    throw new SystemError(`[${uri}] is not a valid HTTP URL`);
  }
  const port = match[8];
  const builder: UriBuilder = {
    scheme: scheme ?? null,
    userInfo: match[5] ?? null,
    host: host ?? null,
    port: port !== undefined && port !== '' ? port : null,
    path: match[9] ?? '',
    query: new Map(),
    fragment: fragment !== undefined && hasText(fragment) ? fragment : null,
  };
  addQuery(builder, match[11] ?? null);
  return builder;
}

/** 已编码（build(true)）校验：各部分的字符都合法且 `%` 后是两位十六进制。 */
function isEncodedUri(builder: UriBuilder): boolean {
  const queryOk = [...builder.query].every(
    ([name, values]) =>
      isValidEncoded(name, ALLOWED.queryParam) && values.every((value) => value === null || isValidEncoded(value, ALLOWED.queryParam)),
  );
  return (
    (builder.scheme === null || isValidEncoded(builder.scheme, ALLOWED.scheme)) &&
    (builder.userInfo === null || isValidEncoded(builder.userInfo, ALLOWED.userInfo)) &&
    (builder.host === null || builder.host.startsWith('[') || isValidEncoded(builder.host, ALLOWED.host)) &&
    (builder.port === null || /^\d*$/.test(builder.port)) &&
    isValidEncoded(builder.path, ALLOWED.path) &&
    queryOk &&
    (builder.fragment === null || isValidEncoded(builder.fragment, ALLOWED.fragment))
  );
}

/** 校验不通过时的回退：`builder.build().toUri()` 再 `fromUri`，各部分按 java.net.URI 的规则引用。 */
function quoteUri(builder: UriBuilder): void {
  const query = new Map<string, Array<string | null>>();
  for (const [name, values] of builder.query) {
    const quotedName = quoteForUri(name, ';/?:@&=+$,[]');
    const list = query.get(quotedName) ?? [];
    for (const value of values) {
      list.push(value === null ? null : quoteForUri(value, ';/?:@&=+$,[]'));
    }
    query.set(quotedName, list);
  }
  builder.query = query;
  builder.userInfo = builder.userInfo === null ? null : quoteForUri(builder.userInfo, ';:&=+$,');
  builder.path = quoteForUri(builder.path, ';/:@&=+$,');
  builder.fragment = builder.fragment === null ? null : quoteForUri(builder.fragment, ';/?:@&=+$,[]');
}

/** UriComponents#toUriString（未编码状态：各部分原样拼接）。 */
function toUriString(builder: UriBuilder): string {
  let out = '';
  if (builder.scheme !== null) {
    out += `${builder.scheme}:`;
  }
  if (builder.userInfo !== null || builder.host !== null) {
    out += '//';
    if (builder.userInfo !== null) {
      out += `${builder.userInfo}@`;
    }
    if (builder.host !== null) {
      out += builder.host;
    }
    if (builder.port !== null) {
      out += `:${builder.port}`;
    }
  }
  if (builder.path !== '') {
    if (out !== '' && !builder.path.startsWith('/')) {
      out += '/';
    }
    out += builder.path;
  }
  if (builder.query.size > 0) {
    const parts: string[] = [];
    for (const [name, values] of builder.query) {
      for (const value of values) {
        parts.push(value === null ? name : `${name}=${value}`);
      }
    }
    out += `?${parts.join('&')}`;
  }
  if (builder.fragment !== null) {
    out += `#${builder.fragment}`;
  }
  return out;
}

/** java.net.URI#getFragment：按 UTF-8 解码 `%XX`，不合法的序列原样保留。 */
function decodeFragment(fragment: string): string {
  try {
    return decodeURIComponent(fragment);
  } catch {
    return fragment;
  }
}

/** UriComponents#expand：`{变量}` 换成变量值，没有该变量时按 IllegalArgumentException。 */
function expand(template: string, variables: ReadonlyMap<string, string>): string {
  return template.replace(/\{([^/]+?)}/g, (_whole, name: string) => {
    const value = variables.get(name);
    if (value === undefined) {
      throw new SystemError(`Map has no value for '${name}'`);
    }
    return value;
  });
}

/**
 * HttpUtils#append：把参数拼到 base 的查询串（fragment 为 false）或 `#` 之后（fragment 为 true）。
 * query 是（变量名, 值）按顺序的列表，keys 把变量名映射到实际的参数名（没有映射时用变量名）。
 *
 * 查询串模式：参数值按 QUERY_PARAM 规则编码（`+` 不编码，`&`、`=`、空格与 `%` 编码），追加在 base 已有查询参数之后；
 * fragment 模式：base 原有的 fragment（已解码）后接 `名=值`，整体按 FRAGMENT 规则编码（`&`、`=` 不编码），替换 base 的 fragment。
 */
export function appendUri(
  base: string,
  query: ReadonlyArray<readonly [string, string]>,
  keys: ReadonlyMap<string, string> | null,
  fragment: boolean,
): string {
  const builder = fromUriString(base);
  if (!isEncodedUri(builder)) {
    quoteUri(builder);
  }
  const variables = new Map<string, string>(query);
  if (fragment) {
    let template = builder.fragment === null ? '' : decodeFragment(builder.fragment);
    for (const [key] of query) {
      if (template.length > 0) {
        template += '&';
      }
      template += `${keys?.get(key) ?? key}={${key}}`;
    }
    builder.fragment = template === '' ? null : encodeComponent(expand(template, variables), ALLOWED.fragment);
  } else {
    const encoded: string[] = [];
    for (const [key, value] of query) {
      const name = keys?.get(key) ?? key;
      encoded.push(`${encodeComponent(name, ALLOWED.queryParam)}=${encodeComponent(value, ALLOWED.queryParam)}`);
    }
    addQuery(builder, encoded.length === 0 ? null : encoded.join('&'));
  }
  return toUriString(builder);
}

// ---------- OAuth2Utils 的重定向地址 ----------

/** OAuth2Utils#buildAuthorizationCodeRedirectUri。 */
export function buildAuthorizationCodeRedirectUri(redirectUri: string, authorizationCode: string, state: string | null): string {
  const query: Array<[string, string]> = [['code', authorizationCode]];
  if (state !== null) {
    query.push(['state', state]);
  }
  return appendUri(redirectUri, query, null, false);
}

/** Java 的 Object#toString（Jackson 读出的 Map 成员：字符串、整数、浮点数、布尔、列表、对象）。 */
export function javaToString(value: unknown): string {
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  if (value === null || value === undefined) {
    return 'null';
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => javaToString(item)).join(', ')}]`;
  }
  return `{${Object.entries(value as Record<string, unknown>)
    .map(([key, item]) => `${key}=${javaToString(item)}`)
    .join(', ')}}`;
}

/**
 * `JsonUtils.parseObject(text, Map.class)`：空串为 null；不是 JSON 对象时按系统异常（Jackson 抛 JacksonException 后包成
 * RuntimeException）。浮点数按 Java Double 的写法补 `.0`（`1.0` 读成 `1`）。
 */
export function parseJsonMap(text: string | null): Record<string, unknown> | null {
  if (text === null || text === '') {
    return null;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(text, (_key: string, value: unknown, context?: { source?: string }) => {
      if (typeof value === 'number' && context?.source !== undefined && /[.eE]/.test(context.source) && Number.isInteger(value)) {
        return `${value}.0`;
      }
      return value;
    });
  } catch (error) {
    throw new SystemError('JSON 解析失败', { cause: error });
  }
  if (parsed === null) {
    return null;
  }
  if (typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new SystemError('JSON 不是对象，无法读成 Map');
  }
  return parsed as Record<string, unknown>;
}

/**
 * OAuth2Utils#buildImplicitRedirectUri：fragment 里依次是 access_token、token_type、state、expires_in、scope
 * 与附加信息（非 null 的成员，参数名为成员名，变量名带 `extra_` 前缀）。
 */
export function buildImplicitRedirectUri(
  redirectUri: string,
  accessToken: string,
  state: string | null,
  expireTime: Date | null,
  scopes: readonly string[],
  additionalInformation: Record<string, unknown> | null,
): string {
  const vars: Array<[string, string]> = [];
  const keys = new Map<string, string>();
  vars.push(['access_token', accessToken]);
  vars.push(['token_type', TOKEN_TYPE_BEARER]);
  if (state !== null) {
    vars.push(['state', state]);
  }
  if (expireTime !== null) {
    vars.push(['expires_in', getExpiresIn(expireTime).toString()]);
  }
  if (scopes.length > 0) {
    vars.push(['scope', scopes.join(' ')]);
  }
  if (additionalInformation !== null) {
    for (const [key, value] of Object.entries(additionalInformation)) {
      if (value !== null && value !== undefined) {
        keys.set(`extra_${key}`, key);
        vars.push([`extra_${key}`, javaToString(value)]);
      }
    }
  }
  return appendUri(redirectUri, vars, keys, true);
}

/** OAuth2Utils#buildUnsuccessfulRedirect：responseType 不含 `code` 时（token）写在 fragment，否则写在查询串。 */
export function buildUnsuccessfulRedirect(
  redirectUri: string,
  responseType: string,
  state: string | null,
  error: string,
  description: string,
): string {
  const query: Array<[string, string]> = [
    ['error', error],
    ['error_description', description],
  ];
  if (state !== null) {
    query.push(['state', state]);
  }
  return appendUri(redirectUri, query, null, !responseType.includes('code'));
}
