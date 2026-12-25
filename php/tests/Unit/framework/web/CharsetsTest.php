<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\web\Charsets;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class CharsetsTest extends TestCase
{
    /**
     * JDK 17 `new String(bytes, UTF_8)` 实跑：replacements 为 U+FFFD 的个数。
     */
    #[DataProvider('malformed')]
    public function testDecodeUtf8ReplacesLikeJdk(string $bytes, int $replacements): void
    {
        self::assertSame(str_repeat("\u{FFFD}", $replacements) . 'a', Charsets::decodeUtf8($bytes . 'a'));
    }

    /**
     * @return iterable<string, array{string, int}>
     */
    public static function malformed(): iterable
    {
        yield '截断的三字节' => ["\xE4\xB8", 1];
        yield '代理码' => ["\xED\xA0\x80", 1];
        yield '截断的代理码' => ["\xED\xBF", 1];
        yield '代理对' => ["\xED\xA0\xBD\xED\xB8\x80", 2];
        yield '三字节的过长编码' => ["\xE0\x80\x80", 3];
        yield '两字节的过长编码' => ["\xC0\x80", 2];
        yield '超出 U+10FFFF' => ["\xF4\x90\x80\x80", 4];
    }
}
