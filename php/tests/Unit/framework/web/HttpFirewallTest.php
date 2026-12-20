<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\web\Access;
use app\framework\web\binding\SpringNumbers;
use app\framework\web\middleware\HttpFirewall;
use app\framework\web\RouteTable;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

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
        yield 'raw non-ascii' => ["/admin-api/infra/file/1/get/\u{4E2D}.png", true];
        yield 'raw tab' => ["/admin-api/infra/file/1/get/a\tb", true];
    }

    #[DataProvider('paths')]
    public function testRejects(string $path, bool $rejected): void
    {
        self::assertSame($rejected, HttpFirewall::rejects($path), $path);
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
