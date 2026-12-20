/**
 * 进入过滤器链之前拒绝的请求地址，返回 HTTP 400、空响应体（同 PHP `HttpFirewall`）：
 *
 * - Tomcat 10.1 连接器：路径里的编码斜杠 `%2F`（encodedSolidusHandling 默认 reject）与编码反斜杠 `%5C`；
 * - Spring Security 6 默认的 StrictHttpFirewall：原始请求 URI 不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），
 *   含分号、编码的句点或百分号、反斜杠、空字符、换行与回车（含编码写法），或有 ASCII 可打印字符以外的字节。
 *
 * Java 9be291b8 实跑：`/admin-api/infra/file/{id}/get/a/./x.png` 与 `/get/..%2Fx.png` 都是 HTTP 400（共用 E2E
 * test_file_content.test_download_paths、test_infra_file.test_download_errors）。只看路径，不看查询串。
 */
import type { RequestHandler } from 'express';

/** StrictHttpFirewall 默认拒绝的写法（编码字母不分大小写）与 Tomcat 拒绝的编码斜杠、反斜杠。 */
const REJECTED = [';', '%3b', '%2e', '%25', '%2f', '%5c', '\\', '%00', '%0a', '%0d'];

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
  return !isNormalized(path);
}

/** 最先挂载的中间件：被拒绝的路径直接 400、空响应体，不进入 CORS、访问日志、认证与路由。 */
export function httpFirewallMiddleware(): RequestHandler {
  return (request, response, next) => {
    const url = request.originalUrl;
    const query = url.indexOf('?');
    if (rejectsPath(query < 0 ? url : url.slice(0, query))) {
      response.status(400).end();
      return;
    }
    next();
  };
}
