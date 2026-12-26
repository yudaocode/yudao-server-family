/**
 * 文件 URL 的编码与解码（HttpUtils#encodeUrlPath、#decodeUrlPath、#removeUrlQuery，Spring UriUtils#encodePathSegment），
 * 同 Go infra/file/url.go。用例来自 Java 实跑（testdata/java_probe.jsonl）。
 */
import { isIPv6 } from 'node:net';
import path from 'node:path';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { hasText, hutoolTrim, javaTrim } from '../../framework/common/util/string/string.js';
import { javaUtf8 } from '../../framework/web/binding/content-disposition.js';
import { javaParseInteger } from '../../framework/web/json/json-decode.js';

const UPPER_HEX = '0123456789ABCDEF';

function isPathSegmentByte(b: number): boolean {
  return (
    (b >= 0x61 && b <= 0x7a) || (b >= 0x41 && b <= 0x5a) || (b >= 0x30 && b <= 0x39) || "-._~!$&'()*+,;=:@".includes(String.fromCharCode(b))
  );
}

/**
 * Spring UriUtils#encodePathSegment（UTF-8）：路径段允许的字符（RFC 3986 pchar）原样保留，其余按 UTF-8 字节写成大写的
 * %XX（未配对的代理项按 U+FFFD 编码）。
 */
export function encodeUrlPathSegment(segment: string): string {
  let out = '';
  for (const b of Buffer.from(segment, 'utf8')) {
    out += isPathSegmentByte(b) ? String.fromCharCode(b) : `%${UPPER_HEX[b >> 4]}${UPPER_HEX[b & 0xf]}`;
  }
  return out;
}

/** HttpUtils#encodeUrlPath：按 `/` 切段（保留空段），逐段编码后再用 `/` 拼回。 */
export function encodeUrlPath(value: string): string {
  return value === '' ? value : value.split('/').map(encodeUrlPathSegment).join('/');
}

/** `%` 转义不合法（Java IllegalArgumentException，按系统异常）。 */
export class IllegalEscapeError extends SystemError {
  constructor() {
    super('URL 路径里的 % 转义不合法');
  }
}

function hexValue(c: number): number {
  if (c >= 0x30 && c <= 0x39) {
    return c - 0x30;
  }
  if (c >= 0x61 && c <= 0x66) {
    return c - 0x61 + 10;
  }
  if (c >= 0x41 && c <= 0x46) {
    return c - 0x41 + 10;
  }
  return -1;
}

/**
 * HttpUtils#decodeUrlPath：`+` 保持字面，其余按 java.net.URLDecoder（UTF-8）解码。`%` 之后不足两个字符或不是十六进制时
 * 报错；连续的 %XX 合成字节后按 UTF-8 解码，非法序列按 Java 解码器换成 U+FFFD。
 */
export function decodeUrlPath(value: string): string {
  if (value === '') {
    return value;
  }
  let out = '';
  for (let i = 0; i < value.length; ) {
    if (value[i] !== '%') {
      out += value[i];
      i++;
      continue;
    }
    const bytes: number[] = [];
    while (i + 2 < value.length && value[i] === '%') {
      const high = hexValue(value.charCodeAt(i + 1));
      const low = hexValue(value.charCodeAt(i + 2));
      if (high < 0 || low < 0) {
        throw new IllegalEscapeError();
      }
      bytes.push((high << 4) | low);
      i += 3;
    }
    if (i < value.length && value[i] === '%') {
      throw new IllegalEscapeError();
    }
    out += javaUtf8(Uint8Array.from(bytes));
  }
  return out;
}

/** HttpUtils#removeUrlPathQueryAndFragment：从第一个 `?`，或在它之前出现的第一个 `#` 处截断。 */
export function removeUrlPathQueryAndFragment(value: string): string {
  let end = value.length;
  const query = value.indexOf('?');
  if (query >= 0) {
    end = query;
  }
  const fragment = value.indexOf('#');
  if (fragment >= 0 && fragment < end) {
    end = fragment;
  }
  return value.slice(0, end);
}

/**
 * HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则由 hutool UrlBuilder 用 `java.net.URL` 解析后重新拼出
 * `协议://主机[:端口]路径`：协议转小写，用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面，不完整的 `%` 原样保留）
 * 再按路径段编码。`java.net.URL` 解析不了的地址，hutool 当作本地文件路径，得到 `file:` 加绝对路径（相对路径拼进程的工作目录）。
 */
export function removeUrlQuery(raw: string, cwd: string = process.cwd()): string {
  if (!raw.includes('?')) {
    return raw;
  }
  const text = hutoolTrim(raw);
  if (text.startsWith('classpath:')) {
    // hutool 按类路径资源查找，找不到时 Java 抛空指针。文案固定、不带原地址：系统异常会写进日志，地址可能带预签名查询串
    throw new SystemError('文件 URL 无法解析');
  }
  const url = parseJavaUrl(text);
  if (url !== null) {
    return url.prefix + rebuildPath(url.path);
  }
  // Hutool's UrlBuilder rejects malformed bracketed HTTP(S) authorities.
  // Do not silently register such a caller supplied URL as a local file.
  if (looksLikeMalformedHttpBracket(text)) {
    throw new SystemError('文件 URL 无法解析');
  }
  return localFileUrl(text, cwd);
}

function looksLikeMalformedHttpBracket(text: string): boolean {
  const lower = text.toLowerCase();
  return (lower.startsWith('http://[') || lower.startsWith('https://[')) && !text.slice(8).includes(']');
}

/** JDK 自带、构造 `java.net.URL` 时认识的协议（`jar:` 等嵌套地址不支持，按不认识处理），其余报 unknown protocol。 */
const URL_SCHEMES = new Set(['http', 'https', 'ftp', 'file', 'mailto']);

/** `new URL(text)` 与 `URLStreamHandler#parseURL`：返回 `协议:[//主机[:端口]]` 与路径，解析不了（MalformedURLException）时为 null。 */
function parseJavaUrl(text: string): { prefix: string; path: string } | null {
  const spec = javaTrim(text).replace(/^url:/i, '');
  const colon = spec.indexOf(':');
  const scheme = spec.slice(0, Math.max(colon, 0)).toLowerCase();
  if (!URL_SCHEMES.has(scheme)) {
    return null;
  }
  const rest = spec.slice(colon + 1).split('#', 1)[0]!;
  if (scheme === 'mailto') {
    const query = rest.lastIndexOf('?');
    return hasText(rest) ? { prefix: 'mailto:', path: query < 0 ? rest : rest.slice(0, query) } : null;
  }
  const hierarchy = rest.split('?', 1)[0]!;
  if (!hierarchy.startsWith('//') || hierarchy.startsWith('////')) {
    return { prefix: `${scheme}:`, path: hierarchy };
  }
  const slash = hierarchy.indexOf('/', 2);
  const end = slash < 0 ? hierarchy.length : slash;
  const host = parseUrlHost(hierarchy.slice(2, end));
  return host === null ? null : { prefix: `${scheme}:${host === '' ? '' : `//${host}`}`, path: hierarchy.slice(end) };
}

/** 主机不能含的字符（IPAddressUtil 的检查）：控制字符（空格除外），以及兼容分解后含 `/ ? # @ :` 的字符。 */
const ILLEGAL_HOST = /(?! )[\0-\x20\x7f\u2047-\u2049\u2100\u2101\u2105\u2106\u2a74\ufe55\ufe56\ufe5f\ufe6b\uff03\uff0f\uff1a\uff1f\uff20]/;

/** 去掉用户信息后的 `主机[:端口]`；含多个 `@` 时主机与端口都为空，不合法时为 null。 */
function parseUrlHost(authority: string): string | null {
  const at = authority.indexOf('@');
  const server = authority.slice(at + 1);
  if (at >= 0 && server.includes('@')) {
    return '';
  }
  let host: string;
  let portText: string;
  if (server.startsWith('[')) {
    const end = server.indexOf(']');
    const literal = server.slice(1, Math.max(end, 1));
    const zone = literal.indexOf('%');
    if (zone === literal.length - 1 || !isIPv6(zone < 0 ? literal : literal.slice(0, zone))) {
      return null;
    }
    host = server.slice(0, end + 1);
    portText = server.slice(end + 1);
    if (portText !== '' && !portText.startsWith(':')) {
      return null;
    }
    portText = portText.slice(1);
  } else {
    const colon = server.indexOf(':');
    host = colon < 0 ? server : server.slice(0, colon);
    portText = colon < 0 ? '' : server.slice(colon + 1);
  }
  if (ILLEGAL_HOST.test(host)) {
    return null;
  }
  // -1 表示没有端口
  const port = portText === '' ? -1n : javaParseInteger(portText, -(2n ** 31n), 2n ** 31n - 1n);
  if (port === null || port < -1n) {
    return null;
  }
  return port === -1n ? host : `${host}:${port}`;
}

/**
 * `new File(text).toURI()` 再交给 UrlBuilder：合并重复的 `/`，不处理 `.` 与 `..`。URI 只编码 `%`、`?`、`#`、控制字符与空格类
 * 字符，U+FEFF 等零宽字符留到 {@link rebuildPath} 时可能被去掉。
 */
function localFileUrl(text: string, cwd: string): string {
  const file = text.startsWith('/') ? text : `${cwd.split(path.sep).join('/')}/${text}`;
  const absolute = `/${file.split('/').filter((segment) => segment !== '').join('/')}`;
  return `file:${rebuildPath(absolute.replace(/[%?#\0-\x20\x7f-\xa0\p{Zs}\p{Zl}\p{Zp}]/gu, encodeURIComponent))}`;
}

/** hutool UrlPath：去掉首尾各一个 `/` 与空白后按 `/` 切段，每段解码后按路径段编码；结尾的 `/` 保留。 */
export function rebuildPath(value: string): string {
  const trimmed = hutoolTrim(hutoolTrim(value).replace(/^\//, '').replace(/\/$/, ''));
  const result = trimmed === '' ? '' : trimmed.split('/').map((segment) => `/${encodeUrlPathSegment(decodeLenient(segment))}`).join('');
  return value.endsWith('/') && !result.endsWith('/') ? `${result}/` : result;
}

/** hutool URLDecoder（UTF-8，`+` 保持字面）：不完整的 `%` 原样保留。 */
function decodeLenient(segment: string): string {
  const data = Buffer.from(segment, 'utf8');
  const out: number[] = [];
  for (let i = 0; i < data.length; i++) {
    const high = data[i] === 0x25 && i + 2 < data.length ? hexValue(data[i + 1]!) : -1;
    const low = high < 0 ? -1 : hexValue(data[i + 2]!);
    if (low < 0) {
      out.push(data[i]!);
    } else {
      out.push((high << 4) | low);
      i += 2;
    }
  }
  return javaUtf8(Uint8Array.from(out));
}
