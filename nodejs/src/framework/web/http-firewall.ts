/**
 * 请求方法与地址的两道检查，被拒的请求都返回 HTTP 400：
 *
 * - {@link installConnector} 对应 Tomcat 10.1 连接器，在 Express 之前执行，不带 CORS 响应头，也不写访问日志：路径与查询串里未编码的双引号、井号、
 *   尖括号、方括号、反斜杠、`^`、反引号、花括号、竖线，以及 ASCII 可打印字符以外的字节；路径里的编码斜杠 `%2F`（encodedSolidusHandling
 *   默认 reject）、编码反斜杠 `%5C`、空字符 `%00`，不能按 UTF-8 解码的百分号编码（`%zz`、`%80`），不以 `/` 开头，`..` 越过根目录；
 *   `TRACE` 方法；Host 头重复或写法不合法。路径参数（`;` 到下一个 `/`）先去掉再看编码与 `..`，所以 `/a;%zz` 留给下面的防火墙拒绝。
 *   Java 的响应体是 Tomcat 的 HTML 错误页，这里为空。`OPTIONS *` 也在这一层返回，200 带 `Allow`。
 * - {@link rejectedByFirewall} 对应 Spring Security 6 默认的 StrictHttpFirewall，在 CORS、访问日志、租户上下文之后，认证之前：原始请求 URI
 *   不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），含分号、编码的句点或百分号、换行、回车与 U+2028、U+2029。
 *   只看路径，不看查询串。Java 转到 `/error` 后按未登录写出 JSON；非标准方法在转发时再次被拒，响应体为空。
 *
 * 状态码、响应头与响应体以 Java 9be291b8 完整服务的实跑为准。
 */
import type { IncomingMessage, RequestListener, Server } from 'node:http';
import { isIPv4, isIPv6 } from 'node:net';

import type { Request, Response } from 'express';

import { GlobalErrorCodes } from '../common/exception/service-exception.js';
import { error as errorResult } from '../common/pojo/common-result.js';

/** Tomcat 不接受的未编码字符，路径与查询串都检查；编码后的写法（`%5B`、`%7B`）放行。 */
const UNENCODED = /[^\x20-\x7e]|["#<>[\\\]^`{|}]/;

/** 绝对形式的请求目标：用户信息、主机（含端口）、其余部分。 */
const ABSOLUTE_FORM = /^https?:\/\/(?:([^/?@]*)@)?([^/?@]*)(.*)$/is;

/** 主机与端口：域名或 IPv4 每段以字母、数字开头和结尾，末尾可以有句点；IPv6 写在方括号里；端口可以为空。 */
const HOST = /^(?:[a-z\d]+(?:-+[a-z\d]+)*(?:\.[a-z\d]+(?:-+[a-z\d]+)*)*\.?|\[([\da-f:.]+)\])(?::(\d*))?$/i;

/** 缺右方括号的 IPv6：IPv4 尾段之前的部分、尾段。尾段的第一个数先按 IPv6 的一组检查，最多四位。 */
const UNCLOSED_IPV6 = /^\[([\da-f:]*:)([\da-f]{1,4}\..*)$/i;

/** Tomcat 按 IPv4 读尾段时会停下的开头：若干个 0～255 的数之后，遇到冒号或超过 255 的数。 */
const IPV4_STOP = /^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.)*(?:(?:0|[1-9]\d{0,2})?:|25[6-9]|2[6-9]\d|[3-9]\d\d|[1-9]\d{3})/;

/** Tomcat 按 int 读端口，不限 65535，超出 int 才拒绝。 */
const MAX_PORT = 0x7fffffff;

/** 路径参数：`;` 到下一个 `/` 之前。 */
const PATH_PARAMETER = /;[^/]*/g;

/** Tomcat 在路径里拒绝的编码写法（不区分编码字母大小写）。 */
const CONNECTOR_REJECTED = /%(?:2f|5c|00)/i;

/** StrictHttpFirewall 默认拒绝的写法（不区分编码字母大小写）。 */
const FIREWALL_REJECTED = /;|%(?:3b|2e|25|0a|0d|e2%80%a[89])/i;

/** StrictHttpFirewall 默认只放行的请求方法。 */
const ALLOWED_METHODS = new Set(['DELETE', 'GET', 'HEAD', 'OPTIONS', 'PATCH', 'POST', 'PUT']);

/** 按 UTF-8 解码路径；百分号编码不完整，或解出的字节不是合法的 UTF-8 时返回 null。 */
function decodePath(path: string): string | null {
  try {
    return decodeURIComponent(path);
  } catch {
    return null;
  }
}

/** 解码后的路径以 `/` 开头，且逐段处理时 `..` 不越过根目录（CoyoteAdapter#normalize）。 */
function staysUnderRoot(path: string): boolean {
  if (!path.startsWith('/')) {
    return false;
  }
  let depth = 0;
  for (const segment of path.split('/')) {
    if (segment === '..') {
      depth -= 1;
    } else if (segment !== '' && segment !== '.') {
      depth += 1;
    }
    if (depth < 0) {
      return false;
    }
  }
  return true;
}

/** 原始请求 URI 里的路径，不含查询串。 */
function pathOf(url: string): string {
  const query = url.indexOf('?');
  return query < 0 ? url : url.slice(0, query);
}

/** 主机与端口能否被 Tomcat 接受（HttpParser#readHostDomainName、readHostIPv6），可以为空。 */
function acceptableHost(host: string): boolean {
  if (host === '') {
    return true;
  }
  const match = HOST.exec(host);
  if (match === null) {
    return acceptableUnclosedIPv6(host);
  }
  return (match[1] === undefined || isIPv6(match[1])) && Number(match[2] ?? '') <= MAX_PORT;
}

/**
 * 缺右方括号的 IPv6 能否被 Tomcat 接受（HttpParser#readHostIPv4）：读 IPv4 尾段时遇到冒号或超过 255 的数就停下，不再要求右方括号。
 * 停下时正好是完整的 IPv4，冒号后面不能再有内容；否则整个尾段改按域名加端口检查。例如 `[::1.2.3.4:`、`[::1.2.3:80`、`[::1.2.3.256` 都放行。
 */
function acceptableUnclosedIPv6(host: string): boolean {
  const [, head = '', tail = ''] = UNCLOSED_IPV6.exec(host) ?? [];
  if (!isIPv6(`${head}0.0.0.0`) || !IPV4_STOP.test(tail)) {
    return false;
  }
  const [ipv4 = ''] = tail.split(':', 1);
  return isIPv4(ipv4) ? tail === `${ipv4}:` : acceptableHost(tail);
}

/**
 * 检查主机并去掉绝对形式请求目标（`http://主机/路径`，也接受 https）的协议、用户信息与主机，其它写法原样返回（Http11Processor#prepareRequest）。
 * 返回 null 时按 400 拒绝：Host 头多于一个（值相同也算）；主机写法不合法；绝对形式的用户信息里有未编码的字符，或 HTTP/1.1 的主机、端口与 Host 头不一致。
 * HTTP/1.0 的绝对形式以请求目标里的主机为准，不看 Host 头的写法。
 */
export function originFormOf(request: IncomingMessage): string | null {
  const url = request.url ?? '';
  const [hostHeader, ...duplicates] = request.headersDistinct.host ?? [];
  if (duplicates.length > 0) {
    return null;
  }
  const match = ABSOLUTE_FORM.exec(url);
  if (match === null) {
    return acceptableHost(hostHeader ?? '') ? url : null;
  }
  const [, userInfo = '', host = '', rest = ''] = match;
  const sameHost = request.httpVersion === '1.0' || host.toLowerCase() === hostHeader?.toLowerCase();
  if (!sameHost || !acceptableHost(host) || UNENCODED.test(userInfo)) {
    return null;
  }
  return rest === '' || rest.startsWith('?') ? `/${rest}` : rest;
}

/** Tomcat 连接器是否拒绝这个请求 URI（含查询串）。 */
export function rejectedByConnector(url: string): boolean {
  const path = pathOf(url).replace(PATH_PARAMETER, '');
  const decoded = decodePath(path);
  return UNENCODED.test(url) || CONNECTOR_REJECTED.test(path) || decoded === null || !staysUnderRoot(decoded);
}

/** StrictHttpFirewall 是否拒绝这个请求 URI：含禁用写法，或 isNormalized 不成立（有空段、`.` 段、`..` 段）。 */
export function rejectedByFirewall(url: string): boolean {
  const path = pathOf(url);
  return FIREWALL_REJECTED.test(path) || path.includes('//') || path.split('/').some((segment) => segment === '.' || segment === '..');
}

/**
 * 在 server 与 Express 应用之间装上 Tomcat 连接器的检查，返回检查后再交给应用的处理函数（WebSocket 升级请求也用它）。应用看到的都是以 `/` 开头的地址。
 * 不能写成 Express 中间件：Express 在第一个中间件之前就用 `url.parse` 解析请求目标，`http://a%zz@主机/` 解析失败，直接返回 404。
 */
export function installConnector(server: Server, app: RequestListener): RequestListener {
  const listener: RequestListener = (request, response) => {
    const target = request.url ?? '';
    const url = originFormOf(request);
    if (request.method === 'OPTIONS' && pathOf(target) === '*' && !UNENCODED.test(target)) {
      // 主机被拒时 Tomcat 同样带 Allow
      response.statusCode = url === null ? 400 : 200;
      response.setHeader('Allow', 'GET, HEAD, POST, PUT, DELETE, OPTIONS').end();
      return;
    }
    if (url === null || rejectedByConnector(url)) {
      response.statusCode = 400;
      response.end();
      return;
    }
    if (request.method === 'TRACE') {
      response.statusCode = 400;
      response.setHeader('Allow', 'HEAD, DELETE, POST, GET, OPTIONS, PUT').end();
      return;
    }
    request.url = url;
    app(request, response);
  };
  server.removeAllListeners('request').on('request', listener);
  return listener;
}

/** StrictHttpFirewall 的检查：被拒时写出响应并返回 true。先查方法，再查路径。 */
export function rejectRequest(request: Request, response: Response): boolean {
  if (!ALLOWED_METHODS.has(request.method)) {
    response.status(400).end();
    return true;
  }
  if (rejectedByFirewall(request.originalUrl)) {
    const { code, msg } = GlobalErrorCodes.UNAUTHORIZED;
    response.status(400).type('application/json').send(JSON.stringify(errorResult(code, msg)));
    return true;
  }
  return false;
}
