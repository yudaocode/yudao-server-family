<?php

declare(strict_types=1);

namespace app\framework\web\middleware;

use app\framework\web\HttpRequest;
use think\Response;

/**
 * 进入控制器之前拒绝的请求地址，返回 HTTP 400、空响应体（只比状态码）：
 *
 * - Tomcat 10.1 连接器：路径里的编码斜杠 `%2F`（encodedSolidusHandling 默认 reject）与编码反斜杠 `%5C`（不允许反斜杠），
 *   以及百分号编码不完整或解码后不是合法 UTF-8 的路径；路径与查询串里未编码的双引号、井号、尖括号、方括号、反斜杠、`^`、
 *   反引号、花括号、竖线和 ASCII 可打印字符以外的字节；
 * - Spring Security 6 默认的 StrictHttpFirewall：原始请求 URI 不是规范路径（`//`、`/./`、`/../`、以 `/.` 或 `/..` 结尾），
 *   含分号、编码的句点或百分号、空字符、换行、回车、U+2028、U+2029；请求方法不在 METHODS 里。
 *
 * Java 9be291b8 实跑：`/admin-api/infra/file/{id}/get/a/./x.png` 与 `/get/..%2Fx.png` 都是 HTTP 400（共用 E2E
 * test_file_content.test_download_paths、test_infra_file.test_download_errors），`PROPFIND`、`FOO`、`TRACE` 也是。
 * 查询串只查未编码的字符，`%5B`、`%ff`、`;`、`//` 都放行。`TRACE` 在 nginx 就返回 405，到不了这里。
 */
final class HttpFirewall
{
    /** Tomcat 不接受的未编码字符，路径与查询串都查。 */
    private const string UNENCODED = '/[^\x20-\x7E]|["#<>\[\\\\\]^`{|}]/';

    /** StrictHttpFirewall 默认拒绝的写法（不区分编码字母大小写）与 Tomcat 拒绝的编码斜杠、反斜杠，只查路径。 */
    private const array REJECTED = [';', '%3b', '%2e', '%25', '%2f', '%5c', '%00', '%0a', '%0d', '%e2%80%a8', '%e2%80%a9'];

    /** StrictHttpFirewall 默认允许的请求方法，区分大小写。 */
    private const array METHODS = ['DELETE', 'GET', 'HEAD', 'OPTIONS', 'PATCH', 'POST', 'PUT'];

    public function handle(HttpRequest $request, \Closure $next): Response
    {
        if (!in_array($request->server('REQUEST_METHOD'), self::METHODS, true)
            || self::rejects((string) $request->server('REQUEST_URI'))) {
            return Response::create('', 'html', 400)->header(['Content-Type' => '']);
        }

        return $next($request);
    }

    /**
     * @param string $uri 原始请求 URI，含查询串
     */
    public static function rejects(string $uri): bool
    {
        if (preg_match(self::UNENCODED, $uri) === 1) {
            return true;
        }
        $path = explode('?', $uri, 2)[0];
        $lower = strtolower($path);
        foreach (self::REJECTED as $token) {
            if (str_contains($lower, $token)) {
                return true;
            }
        }

        return preg_match('/%(?![0-9a-f]{2})/', $lower) === 1
            || !mb_check_encoding(rawurldecode($path), 'UTF-8')
            || !self::isNormalized($path);
    }

    /**
     * StrictHttpFirewall#isNormalized：没有空段、`.` 段与 `..` 段（开头的 `/` 之外）。
     */
    private static function isNormalized(string $path): bool
    {
        if (str_contains($path, '//')) {
            return false;
        }
        foreach (explode('/', $path) as $segment) {
            if ($segment === '.' || $segment === '..') {
                return false;
            }
        }

        return true;
    }
}
