<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\common\exception\ServiceException;
use app\framework\web\UrlSpec;
use app\framework\web\Validation;
use app\system\user\AdminUserManageService;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * Hibernate @URL 先 `new java.net.URL(spec)`：期望取自 JDK 实跑（同 Go `TestJavaURLValid`，
 * output/go/spring-probe/result-url.log）。另含 Hutool StrUtil.isBlank 的边界。
 */
final class UrlSpecTest extends TestCase
{
    /**
     * @return list<array{string, bool}>
     */
    public static function specs(): array
    {
        return [
            ['http://a.com', true],
            ['http://a.com:80/x', true],
            ['http://a.com:x/x', false],
            ['http://a.com:/x', true],
            ['http://a.com:-1/', true],
            ['http://a.com:-2/', false],
            ['http://a.com:+80/', true],
            ['http://a.com:99999999999/', false],
            ['http://a.com:65536/', true],
            ['http://u@a.com:8x/', false],
            ['http://u@v@a.com:8x/', true],
            ['http://[::1]:80/', true],
            ['http://[::1/', false],
            ['http://[::1]:y/', false],
            ['http://a.com:8x?q', false],
            ['http://a.com?x:y', true],
            ['http://a.com/p:8x', true],
            ['http://a.com#:8x', true],
            ['http://a.com:8x#f', false],
            ['  http://a.com:8x ', false],
            ['url:http://a.com', true],
            ['URL:http://a.com:8x', false],
            ['HTTP://a.com', true],
            ['https://a.com:443', true],
            ['ftp://a.com:2x', false],
            ['file:///tmp/a', true],
            ['file://h:9x/a', false],
            ['jar:http://a.com!/x', true],
            ['jar:http://a.com/x', false],
            ['mailto:a@b.com', true],
            ['jrt:/java.base', true],
            ['http:', true],
            ['http:a.com:8x', true],
            ['http:/a.com:8x', true],
            ['http://', true],
            ['http://:80', true],
            ['http://a.com:8 0/', false],
            ['1http://a.com', false],
            ['ht tp://a.com', false],
            ['x-y://a', false],
            ['data:text/plain,1', false],
            ["http://a.com:\u{0668}\u{0660}/", true],
            ['http://a.com:0x50/', false],
            ['http:\\\\a.com:8x', true],
        ];
    }

    #[DataProvider('specs')]
    public function testJavaUrl(string $spec, bool $valid): void
    {
        self::assertSame($valid, UrlSpec::isValid($spec), $spec);
    }

    public function testParseJavaInt(): void
    {
        self::assertSame(80, UrlSpec::parseJavaInt("\u{0668}\u{0660}"));
        self::assertSame(7, UrlSpec::parseJavaInt("\u{FF17}"));
        self::assertSame(-2147483648, UrlSpec::parseJavaInt('-2147483648'));
        self::assertNull(UrlSpec::parseJavaInt('2147483648'));
        self::assertNull(UrlSpec::parseJavaInt('+'));
    }

    public function testUrlConstraint(): void
    {
        Validation::check(['avatar' => null], ['avatar' => [Validation::url('头像地址格式不正确')]]);
        Validation::check(['avatar' => ''], ['avatar' => [Validation::url('头像地址格式不正确')]]);
        $this->expectException(ServiceException::class);
        Validation::check(['avatar' => 'http://a.com:8x/a.png'], ['avatar' => [Validation::url('头像地址格式不正确')]]);
    }

    public function testHutoolIsBlank(): void
    {
        foreach (['', ' ', "\t\n", "\u{00A0}", "\u{3000}", "\u{FEFF}", "\u{3164}"] as $blank) {
            self::assertTrue(AdminUserManageService::isBlank($blank), bin2hex($blank));
        }
        foreach (['a', ' a ', "\u{200B}"] as $text) {
            self::assertFalse(AdminUserManageService::isBlank($text), bin2hex($text));
        }
    }
}
