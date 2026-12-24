/**
 * 请求方法与地址的两道检查，被拒的请求都返回 HTTP 400：
 *
 * - {@link connectorMiddleware} 对应 Tomcat 10.1 连接器，最先挂载，不带 CORS 响应头，也不写访问日志：路径与查询串里未编码的双引号、井号、
 *   尖括号、方括号、反斜杠、`^`、反引号、花括号、竖线，以及 ASCII 可打印字符以外的字节；路径里的编码斜杠 `%2F`（encodedSolidusHandling
 *   默认 reject）、编码反斜杠 `%5C`、空字符 `%00`，以及不能按 UTF-8 解码的百分号编码（`%zz`、`%80`）；`TRACE` 方法。
 *   Java 的响应体是 Tomcat 的 HTML 错误页，这里为空。
 * - {@link rejectedByFirewall} 对应 Spring Security 6 默认的 StrictHttpFirewall，在 CORS、访问日志、租户上下文之后，认证之前：原始请求 URI
 *   不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），含分号、编码的句点或百分号、换行、回车与 U+2028、U+2029。
 *   只看路径，不看查询串。Java 转到 `/error` 后按未登录写出 JSON；非标准方法在转发时再次被拒，响应体为空。
 *
 * 状态码、响应头与响应体以 Java 9be291b8 完整服务的实跑为准。
 */
import type { Request, RequestHandler, Response } from 'express';

import { GlobalErrorCodes } from '../common/exception/service-exception.js';
import { error as errorResult } from '../common/pojo/common-result.js';

/** Tomcat 不接受的未编码字符，路径与查询串都检查；编码后的写法（`%5B`、`%7B`）放行。 */
const UNENCODED = /[^\x20-\x7e]|["#<>[\\\]^`{|}]/;

/** Tomcat 在路径里拒绝的编码写法（不区分编码字母大小写）。 */
const CONNECTOR_REJECTED = /%(?:2f|5c|00)/i;

/** StrictHttpFirewall 默认拒绝的写法（不区分编码字母大小写）。 */
const FIREWALL_REJECTED = /;|%(?:3b|2e|25|0a|0d|e2%80%a[89])/i;

/** StrictHttpFirewall 默认只放行的请求方法。 */
const ALLOWED_METHODS = new Set(['DELETE', 'GET', 'HEAD', 'OPTIONS', 'PATCH', 'POST', 'PUT']);

/** Tomcat 按 UTF-8 解码路径：百分号编码不完整，或解出的字节不是合法的 UTF-8 时拒绝。 */
function isDecodable(path: string): boolean {
  try {
    decodeURIComponent(path);
    return true;
  } catch {
    return false;
  }
}

/** 原始请求 URI 里的路径，不含查询串。 */
function pathOf(url: string): string {
  const query = url.indexOf('?');
  return query < 0 ? url : url.slice(0, query);
}

/** Tomcat 连接器是否拒绝这个请求 URI（含查询串）。 */
export function rejectedByConnector(url: string): boolean {
  const path = pathOf(url);
  return UNENCODED.test(url) || CONNECTOR_REJECTED.test(path) || !isDecodable(path);
}

/** StrictHttpFirewall 是否拒绝这个请求 URI：含禁用写法，或 isNormalized 不成立（有空段、`.` 段、`..` 段）。 */
export function rejectedByFirewall(url: string): boolean {
  const path = pathOf(url);
  return FIREWALL_REJECTED.test(path) || path.includes('//') || path.split('/').some((segment) => segment === '.' || segment === '..');
}

/** Tomcat 连接器的检查，最先挂载。 */
export function connectorMiddleware(): RequestHandler {
  return (request, response, next) => {
    if (rejectedByConnector(request.originalUrl)) {
      response.status(400).end();
      return;
    }
    if (request.method === 'TRACE') {
      response.status(400).setHeader('Allow', 'HEAD, DELETE, POST, GET, OPTIONS, PUT').end();
      return;
    }
    next();
  };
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
