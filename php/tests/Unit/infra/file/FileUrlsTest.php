<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\web\HttpUtils;
use app\infra\file\FileUrls;
use PHPUnit\Framework\TestCase;

/**
 * HttpUtils#encodeUrlPath（Spring UriUtils#encodePathSegment，UTF-8）与 AbstractFileClient#formatFileUrl。
 */
final class FileUrlsTest extends TestCase
{
    public function testEncodeUrlPath(): void
    {
        $cases = [
            '' => '',
            'public/a.jpg' => 'public/a.jpg',
            // pchar：unreserved、sub-delims、`:`、`@` 原样保留
            "AZaz09-._~!$&'()*+,;=:@" => "AZaz09-._~!$&'()*+,;=:@",
            'a b/c?d#e%f' => 'a%20b/c%3Fd%23e%25f',
            '中文/é' => '%E4%B8%AD%E6%96%87/%C3%A9',
            '"<>[]{}|^`' => '%22%3C%3E%5B%5D%7B%7D%7C%5E%60',
            // 按 `/` 切分时保留空段
            'a//b/' => 'a//b/',
            '/' => '/',
            // Java 字符串里没有非法 UTF-8：按 U+FFFD 编码
            "\xff" => '%EF%BF%BD',
        ];
        foreach ($cases as $path => $encoded) {
            self::assertSame($encoded, HttpUtils::encodeUrlPath((string) $path), bin2hex((string) $path));
        }
    }

    public function testFormat(): void
    {
        self::assertSame('http://h:8/x/admin-api/infra/file/12/get/public/a%20b.jpg', FileUrls::format('http://h:8/x', 12, 'public/a b.jpg'));
        // StrUtil.format 把 null 写成 "null"
        self::assertSame('null/admin-api/infra/file/3/get/a', FileUrls::format(null, 3, 'a'));
        self::assertSame('/admin-api/infra/file/3/get/a', FileUrls::format('', 3, 'a'));
    }
}
