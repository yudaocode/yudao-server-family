/**
 * 文件 URL 的编码与解码（HttpUtils#encodeUrlPath、#decodeUrlPath、#removeUrlQuery，Spring UriUtils#encodePathSegment），
 * 同 Go infra/file/url.go。用例来自 Java 实跑（testdata/java_probe.jsonl）。
 */
import { isIPv6 } from 'node:net';
import path from 'node:path';

import { SystemError } from '../../framework/common/exception/service-exception.js';
import { javaUtf8 } from '../../framework/web/binding/content-disposition.js';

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
 * 登记的文件 URL 无法解析（按系统异常）：固定文案，不带原 URL——前端直传后登记的地址可能带预签名查询串或用户信息，
 * 系统异常会写进应用日志与 API 错误日志。
 */
function urlParseError(): SystemError {
  return new SystemError('文件 URL 无法解析');
}

/**
 * HttpUtils#removeUrlQuery：不含 `?` 时原样返回；否则按 hutool UrlBuilder 重新拼出 `协议://主机[:端口]路径`：协议转小写，
 * 用户信息、查询串与片段去掉，路径逐段先解码（`+` 保持字面）再按路径段编码。没有协议的相对地址 Java 退回
 * `new File(url).toURI()`（拼上进程的工作目录），这里同样拼工作目录后按 file 协议输出。
 *
 * 解析的取舍同 Go `url.Parse`：含控制字符、主机含空白、路径里的 `%` 转义不合法时按「无法解析」。
 */
export function removeUrlQuery(raw: string, cwd: string = process.cwd()): string {
  if (!raw.includes('?')) {
    return raw;
  }
  const text = raw.trim();
  if ([...text].some((ch) => ch.charCodeAt(0) < 0x20 || ch.charCodeAt(0) === 0x7f)) {
    throw urlParseError();
  }
  const withoutFragment = text.split('#', 1)[0]!;
  const beforeQuery = withoutFragment.split('?', 1)[0]!;
  const scheme = /^([A-Za-z][A-Za-z0-9+.-]*):/.exec(beforeQuery);
  if (scheme === null) {
    if (beforeQuery.slice(0, beforeQuery.indexOf('/') < 0 ? undefined : beforeQuery.indexOf('/')).includes(':')) {
      throw urlParseError(); // 相对地址的第一段不能含 `:`
    }
    let joined = path.posix.normalize(`${cwd.split(path.sep).join('/')}/${raw}`);
    if (joined.length > 1 && joined.endsWith('/')) {
      joined = joined.slice(0, -1);
    }
    return `file:${rebuildPath(joined)}`;
  }
  let rest = beforeQuery.slice(scheme[0].length);
  let host = '';
  let hasAuthority = false;
  let opaque = '';
  if (rest.startsWith('//')) {
    hasAuthority = true;
    const authorityEnd = rest.indexOf('/', 2);
    const authority = authorityEnd < 0 ? rest.slice(2) : rest.slice(2, authorityEnd);
    rest = authorityEnd < 0 ? '' : rest.slice(authorityEnd);
    host = authority.slice(authority.lastIndexOf('@') + 1);
    if (!validHost(scheme[1]!.toLowerCase(), host)) {
      throw urlParseError();
    }
  } else if (!rest.startsWith('/')) {
    opaque = rest;
    rest = '';
  }
  if (!validEscapes(rest) || !validEscapes(opaque)) {
    throw urlParseError();
  }
  const urlPath = opaque !== '' ? `/${opaque}` : rest;
  let out = `${scheme[1]!.toLowerCase()}:`;
  if (hasAuthority || host !== '' || opaque === '') {
    out += `//${host}`;
  }
  return out + rebuildPath(urlPath);
}

/** Go `validOptionalPort`：空，或 `:` 后全是 ASCII 数字。 */
function validOptionalPort(port: string): boolean {
  return port === '' || /^:[0-9]*$/.test(port);
}

/** Go url 包 encodeHost 模式下不需要转义的 ASCII 字符（字母数字之外）。 */
const HOST_CHARS = new Set("-._~!$&'()*+,;=:[]<>\"");

/**
 * Go url 包 `unescape(host, encodeHost)`：`%` 转义须是两位十六进制，且只能转义非 ASCII 字节（`%25` 除外）；其余 ASCII 字符须是
 * 主机名里允许出现的字符。
 */
function validHostChars(host: string): boolean {
  for (let i = 0; i < host.length; i++) {
    const c = host.charCodeAt(i);
    if (c === 0x25) {
      const high = hexValue(host.charCodeAt(i + 1));
      if (high < 0 || hexValue(host.charCodeAt(i + 2)) < 0 || (high < 8 && host.slice(i, i + 3) !== '%25')) {
        return false;
      }
      i += 2;
    } else if (c < 0x80 && !/[A-Za-z0-9]/.test(host[i]!) && !HOST_CHARS.has(host[i]!)) {
      return false;
    }
  }
  return true;
}

/**
 * Go `url.parseHost`（Go 1.27，http/https 主机只允许一个 `:`）：`[` 只能在开头且要有 `]`，括号内须是 IPv6 地址（IPv4 不行），
 * 端口须是数字。IPv6 的 zone（`%25` 之后）只检查转义格式。
 */
function validHost(scheme: string, host: string): boolean {
  const open = host.lastIndexOf('[');
  if (open > 0) {
    return false;
  }
  if (open === 0) {
    const close = host.lastIndexOf(']');
    if (close < 0 || !validOptionalPort(host.slice(close + 1))) {
      return false;
    }
    const hostname = host.slice(1, close);
    const zone = hostname.indexOf('%25');
    const address = zone >= 0 ? hostname.slice(0, zone) : hostname;
    if (!validHostChars(address) || (zone >= 0 && !validEscapes(hostname.slice(zone)))) {
      return false;
    }
    return isIPv6(address);
  }
  const first = host.indexOf(':');
  if (first >= 0) {
    if (host.lastIndexOf(':') !== first && (scheme === 'http' || scheme === 'https')) {
      return false;
    }
    if (!validOptionalPort(host.slice(first))) {
      return false;
    }
  }
  return validHostChars(host);
}

function validEscapes(value: string): boolean {
  for (let i = 0; i < value.length; i++) {
    if (value[i] === '%') {
      if (hexValue(value.charCodeAt(i + 1)) < 0 || hexValue(value.charCodeAt(i + 2)) < 0) {
        return false;
      }
      i += 2;
    }
  }
  return true;
}

/** hutool UrlPath：按 `/` 切段（保留空段与结尾的 `/`），每段解码后按路径段编码；解码失败的段原样保留。 */
export function rebuildPath(value: string): string {
  return value
    .split('/')
    .map((segment) => {
      try {
        return encodeUrlPathSegment(decodeUrlPath(segment));
      } catch (error) {
        if (error instanceof IllegalEscapeError) {
          return segment;
        }
        throw error;
      }
    })
    .join('/');
}
