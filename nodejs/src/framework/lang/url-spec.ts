/**
 * `new java.net.URL(spec)` 能否成功（Hibernate @URL 的 URLValidator 先这样解析，失败即不通过）。只覆盖 JDK 内置协议与
 * URLStreamHandler#parseURL 的出错分支（与 Go javaURLValid 相同）：
 *   - 去掉首尾 <= U+0020 的字符与可选的 `url:` 前缀；`#` 之后是片段，不参与解析；
 *   - 协议是第一个 `/` 之前、`:` 之前的部分（字母开头，其后字母、数字、`+`、`-`、`.`），不区分大小写，须为 http、https、
 *     ftp、file、jar、mailto、jrt 之一；
 *   - jar：须含 `!/`，`!/` 之前的部分本身是合法 URL；mailto：不再检查；
 *   - 其余：协议后以 `//` 开头（不是 `////`）时取到下一个 `/` 或 `?` 为 authority：含多个 `@` 时不解析主机；`[` 开头须有
 *     `]`（下标大于 2）且中间是 IPv6 地址，`]` 之后只能是 `:端口`；端口按 Integer.parseInt（可带正负号、Unicode 十进制
 *     数字），为空时是 -1，小于 -1 不合法。
 */
import { isIPv6 } from 'node:net';

const INT_MIN = -2147483648;
const INT_MAX = 2147483647;
const DECIMAL_DIGIT = /^\p{Nd}$/u;

function trimControl(text: string): string {
  let start = 0;
  let end = text.length;
  while (start < end && text.charCodeAt(start) <= 0x20) {
    start++;
  }
  while (end > start && text.charCodeAt(end - 1) <= 0x20) {
    end--;
  }
  return text.slice(start, end);
}

/** Character.digit(c, 10)：Unicode 十进制数字按所在连续区段的位置取值（各区段都是 10 个一组）。 */
function digitValue(char: string): number {
  let codePoint = char.codePointAt(0) as number;
  const original = codePoint;
  while (DECIMAL_DIGIT.test(String.fromCodePoint(codePoint - 1))) {
    codePoint--;
  }
  return (original - codePoint) % 10;
}

/** Integer.parseInt(text)：可带一个正负号；溢出或含非十进制数字时失败。 */
export function parseJavaInteger(text: string): number | null {
  const chars = [...text];
  let sign = 1;
  if (chars[0] === '-' || chars[0] === '+') {
    sign = chars[0] === '-' ? -1 : 1;
    chars.shift();
  }
  if (chars.length === 0) {
    return null;
  }
  let value = 0;
  for (const char of chars) {
    if (!DECIMAL_DIGIT.test(char)) {
      return null;
    }
    value = value * 10 + digitValue(char);
    if (sign * value > INT_MAX || sign * value < INT_MIN) {
      return null;
    }
  }
  return sign * value || 0;
}

function validProtocol(protocol: string): boolean {
  return /^[A-Za-z][A-Za-z0-9.+-]*$/.test(protocol);
}

function authorityValid(rest: string): boolean {
  const query = rest.indexOf('?');
  const path = query >= 0 ? rest.slice(0, query) : rest;
  if (path.startsWith('////') || !path.startsWith('//')) {
    return true;
  }
  let authority = path.slice(2);
  const slash = authority.indexOf('/');
  if (slash >= 0) {
    authority = authority.slice(0, slash);
  }
  let host = authority;
  const at = authority.indexOf('@');
  if (at >= 0) {
    if (at !== authority.lastIndexOf('@')) {
      return true;
    }
    host = authority.slice(at + 1);
  }
  let port = '';
  if (host.startsWith('[')) {
    const end = host.indexOf(']');
    if (end <= 2 || !isIPv6(host.slice(1, end))) {
      return false;
    }
    const tail = host.slice(end + 1);
    if (tail !== '') {
      if (!tail.startsWith(':')) {
        return false;
      }
      port = tail.slice(1);
    }
  } else {
    const colon = host.indexOf(':');
    if (colon >= 0) {
      port = host.slice(colon + 1);
    }
  }
  if (port === '') {
    return true;
  }
  const value = parseJavaInteger(port);
  return value !== null && value >= -1;
}

/** `new java.net.URL(spec)` 是否成功。 */
export function isParsableUrl(input: string): boolean {
  let spec = trimControl(input);
  if (spec.length >= 4 && spec.slice(0, 4).toLowerCase() === 'url:') {
    spec = spec.slice(4);
  }
  const hash = spec.indexOf('#');
  if (hash >= 0) {
    spec = spec.slice(0, hash);
  }
  const match = /[:/]/.exec(spec);
  if (match === null || match[0] !== ':' || !validProtocol(spec.slice(0, match.index))) {
    return false;
  }
  const colon = match.index;
  switch (spec.slice(0, colon).toLowerCase()) {
    case 'http':
    case 'https':
    case 'ftp':
    case 'file':
    case 'jrt':
      return authorityValid(spec.slice(colon + 1));
    case 'jar': {
      const index = spec.indexOf('!/');
      return index >= 0 && isParsableUrl(spec.slice(colon + 1, index));
    }
    case 'mailto':
      return true;
    default:
      return false;
  }
}
