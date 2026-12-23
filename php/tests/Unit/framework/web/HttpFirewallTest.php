<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\web\Access;
use app\framework\web\binding\SpringNumbers;
use app\framework\web\HttpRequest;
use app\framework\web\middleware\HttpFirewall;
use app\framework\web\RouteTable;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;
use think\Response;

/**
 * 请求防火墙（StrictHttpFirewall 与 Tomcat 的拒绝写法）、文件下载路由 `/**` 的零段匹配与 Integer.parseInt 的 Unicode 数字。
 */
final class HttpFirewallTest extends TestCase
{
    /**
     * @return iterable<string, array{string, bool}>
     */
    public static function paths(): iterable
    {
        yield 'plain' => ['/admin-api/infra/file/1/get/a/x.png', false];
        yield 'dot in name' => ['/admin-api/infra/file/1/get/a/.x.png', false];
        yield 'encoded space' => ['/admin-api/infra/file/1/get/a%20b.png', false];
        yield 'dot segment' => ['/admin-api/infra/file/1/get/a/./x.png', true];
        yield 'dot dot segment' => ['/admin-api/infra/file/1/get/a/../x.png', true];
        yield 'trailing dot' => ['/admin-api/infra/file/1/get/.', true];
        yield 'double slash' => ['/admin-api//system/user/page', true];
        yield 'encoded slash' => ['/admin-api/infra/file/1/get/..%2Fx.png', true];
        yield 'encoded slash upper' => ['/admin-api/infra/file/1/get/a%2Fb', true];
        yield 'encoded backslash' => ['/admin-api/infra/file/1/get/a%5cb', true];
        yield 'backslash' => ['/admin-api/infra/file/1/get/a\\b', true];
        yield 'semicolon' => ['/admin-api/system/user/page;jsessionid=1', true];
        yield 'encoded period' => ['/admin-api/infra/file/1/get/%2E%2E/x', true];
        yield 'encoded percent' => ['/admin-api/infra/file/1/get/a%25b', true];
        yield 'encoded null' => ['/admin-api/infra/file/1/get/a%00', true];
        yield 'encoded newline' => ['/admin-api/infra/file/1/get/a%0Ab', true];
        // 以下几项与内嵌 Tomcat 10.1.55 加 Spring Security 6.5.11 的实跑一致
        yield 'encoded line separator' => ['/admin-api/system/user/page%e2%80%a8', true];
        yield 'encoded paragraph separator upper' => ['/admin-api/infra/file/1/get/a%E2%80%A9b.png', true];
        yield 'encoded U+202A' => ['/admin-api/infra/file/1/get/a%e2%80%aab.png', false];
        yield 'encoded chinese' => ['/admin-api/infra/file/1/get/%E4%B8%AD.png', false];
        yield 'encoded invalid utf-8' => ['/admin-api/infra/file/1/get/a%ff.png', true];
        yield 'encoded truncated utf-8' => ['/admin-api/infra/file/1/get/a%e2%80', true];
        yield 'encoded overlong period' => ['/admin-api/infra/file/1/get/%c0%ae%c0%ae/x', true];
        yield 'encoded surrogate' => ['/admin-api/infra/file/1/get/a%ed%a0%80', true];
        yield 'malformed encoding' => ['/admin-api/infra/file/1/get/a%zz', true];
        yield 'truncated encoding' => ['/admin-api/infra/file/1/get/a%4', true];
        yield 'raw non-ascii' => ["/admin-api/infra/file/1/get/\u{4E2D}.png", true];
        yield 'raw tab' => ["/admin-api/infra/file/1/get/a\tb", true];
        foreach (str_split('"#<>[\\]^`{|}') as $char) {
            yield 'raw ' . $char => ['/admin-api/system/user/page' . $char, true];
            yield 'raw query ' . $char => ['/admin-api/system/user/page?a=' . $char . '&b=1', true];
            yield 'encoded query ' . $char => ['/admin-api/system/user/page?a=' . rawurlencode($char) . '&b=1', false];
        }
        yield 'raw query name' => ['/admin-api/system/user/page?ids[0]=1', true];
        yield 'raw query non-ascii' => ["/admin-api/system/user/page?a=\u{4E2D}", true];
        yield 'raw query control' => ["/admin-api/system/user/page?a=\x7F", true];
        yield 'query path tokens' => ['/admin-api/system/user/page?a=//./;', false];
        yield 'query malformed encoding' => ['/admin-api/system/user/page?a=%ff%zz%', false];
        yield 'query other characters' => ["/admin-api/system/user/page?a=!$'()*+,-.:=?@_~", false];
    }

    #[DataProvider('paths')]
    public function testRejects(string $uri, bool $rejected): void
    {
        self::assertSame($rejected, HttpFirewall::rejects($uri), $uri);
    }

    public function testRejectsUnknownMethods(): void
    {
        // Java 9be291b8 实跑：PROPFIND、FOO 是 400 空响应体，PATCH 照常进入后面的处理
        foreach (['GET' => 204, 'PATCH' => 204, 'OPTIONS' => 204, 'PROPFIND' => 400, 'FOO' => 400, 'get' => 400, '' => 400] as $method => $status) {
            $request = (new HttpRequest())->withServer(['REQUEST_METHOD' => $method, 'REQUEST_URI' => '/admin-api/system/user/page?pageNo=1']);
            $response = (new HttpFirewall())->handle($request, static fn(): Response => Response::create('', 'html', 204));
            self::assertSame([$status, ''], [$response->getCode(), $response->getContent()], $method);
        }
    }

    public function testWildcardMatchesZeroOrMoreSegments(): void
    {
        $table = new RouteTable('/admin-api');
        $table->get('/infra/file/{configId}/get/**', [self::class, 'handler'], Access::pathPermitAllTenantIgnore());
        $table->post('/infra/file/upload', [self::class, 'handler'], Access::authenticated());
        foreach (['/admin-api/infra/file/4/get', '/admin-api/infra/file/4/get/', '/admin-api/infra/file/4/get/a/b.png'] as $path) {
            self::assertTrue($table->hasPath($path), $path);
            self::assertTrue($table->isPathPermitAll($path), $path);
            self::assertTrue($table->isTenantIgnorePath($path), $path);
        }
        foreach (['/admin-api/infra/file/4/getx', '/admin-api/infra/file//get', '/admin-api/infra/file/4'] as $path) {
            self::assertFalse($table->hasPath($path), $path);
        }
        self::assertTrue($table->hasPath('/admin-api/infra/file/upload'));
        self::assertFalse($table->isPathPermitAll('/admin-api/infra/file/upload'));
    }

    public function testJavaDigits(): void
    {
        self::assertSame('1800', SpringNumbers::javaDigits("\u{FF11}\u{FF18}\u{FF10}\u{FF10}"));
        self::assertSame('600', SpringNumbers::javaDigits("\u{0666}\u{0660}\u{0660}"));
        self::assertSame('-12', SpringNumbers::javaDigits('-12'));
        self::assertSame('+7', SpringNumbers::javaDigits('+7'));
        // 补充平面的数字（数学粗体 1）是代理对，Character.digit(char) 不认
        self::assertNull(SpringNumbers::javaDigits("\u{1D7CF}"));
        foreach (['', '+', '1.0', '1e3', ' 1', '--1', 'x'] as $text) {
            self::assertNull(SpringNumbers::javaDigits($text), $text);
        }
    }

    public static function handler(): void {}
}
