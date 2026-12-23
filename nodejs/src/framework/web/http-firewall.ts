/**
 * 进入过滤器链之前拒绝的请求方法与地址，返回 HTTP 400：
 *
 * - Tomcat 10.1 连接器：路径里的编码斜杠 `%2F`（encodedSolidusHandling 默认 reject）与编码反斜杠 `%5C`，以及不能按 UTF-8 解码的
 *   百分号编码（`%zz`、`%80`）；路径与查询串里未编码的双引号、井号、尖括号、方括号、反斜杠、`^`、反引号、花括号与竖线；
 * - Spring Security 6 默认的 StrictHttpFirewall：原始请求 URI 不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），
 *   含分号、编码的句点或百分号、反斜杠、空字符、换行、回车与 U+2028、U+2029（含编码写法），或有 ASCII 可打印字符以外的字节。
 *
 * Java 9be291b8 实跑：`/admin-api/infra/file/{id}/get/a/./x.png` 与 `/get/..%2Fx.png` 都是 HTTP 400（共用 E2E
 * test_file_content.test_download_paths、test_infra_file.test_download_errors）。除未编码的特殊字符外只看路径，不看查询串。
 */
import type { RequestHandler } from 'express';

/** StrictHttpFirewall 默认拒绝的写法（编码字母不分大小写）与 Tomcat 拒绝的编码斜杠、反斜杠。 */
const REJECTED = [';', '%3b', '%2e', '%25', '%2f', '%5c', '\\', '%00', '%0a', '%0d', '%e2%80%a8', '%e2%80%a9'];

/** Tomcat 按 UTF-8 解码路径：百分号编码不完整，或解出的字节不是合法的 UTF-8 时拒绝。 */
function isDecodable(path: string): boolean {
  try {
    decodeURIComponent(path);
    return true;
  } catch {
    return false;
  }
}

/** StrictHttpFirewall#isNormalized：没有空段（`//`）、`.` 段与 `..` 段。 */
function isNormalized(path: string): boolean {
  if (path.includes('//')) {
    return false;
  }
  return path.split('/').every((segment) => segment !== '.' && segment !== '..');
}

/** 原始请求路径（不含查询串）是否被拒绝。 */
export function rejectsPath(path: string): boolean {
  if (/[^\x20-\x7e]/.test(path)) {
    return true;
  }
  const lower = path.toLowerCase();
  if (REJECTED.some((token) => lower.includes(token))) {
    return true;
  }
  return !isNormalized(path) || !isDecodable(path);
}

/** StrictHttpFirewall 默认只放行的请求方法，其它方法（TRACE、PROPFIND 等）返回 400。 */
const ALLOWED_METHODS = new Set(['DELETE', 'GET', 'HEAD', 'OPTIONS', 'PATCH', 'POST', 'PUT']);

/** Tomcat 不接受的未编码字符，路径与查询串都检查；编码后的写法（`%5B`、`%7B`）放行。 */
const UNENCODED = /["#<>[\\\]^`{|}]/;

/** 最先挂载的中间件：被拒绝的方法与路径直接 400、空响应体，不进入 CORS、访问日志、认证与路由。 */
export function httpFirewallMiddleware(): RequestHandler {
  return (request, response, next) => {
    const url = request.originalUrl;
    const query = url.indexOf('?');
    if (!ALLOWED_METHODS.has(request.method) || UNENCODED.test(url) || rejectsPath(query < 0 ? url : url.slice(0, query))) {
      response.status(400).end();
      return;
    }
    next();
  };
}
