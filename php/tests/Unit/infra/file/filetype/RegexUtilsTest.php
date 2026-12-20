<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\filetype;

use app\infra\file\filetype\MediaType;
use app\infra\file\filetype\RegexUtils;
use app\infra\file\filetype\UnsupportedRegexException;
use PHPUnit\Framework\TestCase;

/**
 * Java 正则到 PCRE 的翻译、MediaType 解析等内部构件的行为。
 */
final class RegexUtilsTest extends TestCase
{
    public function testDotAllAndLineTerminators(): void
    {
        $plain = RegexUtils::compile('a.b', false, false);
        self::assertTrue($plain->matches('axb'));
        self::assertFalse($plain->matches("a\nb"));
        self::assertFalse($plain->matches("a\rb"));
        self::assertFalse($plain->matches("a\x85b"));
        self::assertTrue($plain->matches("a\x00b"));
        $dotAll = RegexUtils::compile('(?s)a.b', false, false);
        self::assertTrue($dotAll->matches("a\nb"));
        self::assertTrue($dotAll->matches("a\xFFb"));
    }

    public function testClassShorthandsAreAscii(): void
    {
        $re = RegexUtils::compile('\\d\\s\\w', false, false);
        self::assertTrue($re->matches("7\x0Bz"));
        self::assertTrue($re->matches("7\x0C_"));
        self::assertFalse($re->matches("7 \xE9"));
    }

    public function testWordBoundaryOnlyAtTheEnd(): void
    {
        $re = RegexUtils::compile('(?s)^\\s*(?:strict\\s+)?(?:di)?graph\\b', false, false);
        self::assertTrue($re->matches('digraph'));
        self::assertTrue($re->matches('  strict graph {'));
        self::assertFalse($re->matches('graphx'));
        // Java 的 \b 把 Latin-1 字母当作单词字符
        self::assertFalse($re->matches("graph\xE9"));
        $this->expectException(UnsupportedRegexException::class);
        RegexUtils::compile('a\\bc', false, false);
    }

    public function testBackReferenceAndLookbehindAreUnsupported(): void
    {
        foreach (['(a)\\1', '(?<=a)b', 'a*+'] as $pattern) {
            try {
                RegexUtils::compile($pattern, false, false);
                self::fail('应当不支持：' . $pattern);
            } catch (UnsupportedRegexException) {
                $this->addToAssertionCount(1);
            }
        }
    }

    public function testCodePointsAboveLatin1NeverMatch(): void
    {
        $re = RegexUtils::compile("a\u{0100}", false, false);
        self::assertFalse($re->matches("a\x00"));
        self::assertFalse($re->matches("a\xC4\x80"));
    }

    public function testGlobAnchoredBothEnds(): void
    {
        $re = RegexUtils::compile('\\Ai_.*\\.txt\\z', true, true);
        self::assertTrue($re->matches('i_中文.txt'));
        self::assertFalse($re->matches('xi_a.txt'));
        self::assertFalse($re->matches("i_a.txt\n"));
    }

    public function testMediaTypeParsing(): void
    {
        self::assertSame('text/plain', MediaType::parse('TEXT/Plain')?->toString());
        self::assertSame('text/plain; charset=UTF-8', MediaType::parse('text/plain;charset=UTF-8')?->toString());
        self::assertSame('text/plain; charset=utf-8', MediaType::parse('charset=utf-8; text/plain')?->toString());
        self::assertNull(MediaType::parse('plain'));
        self::assertNull(MediaType::parse('a/b/c'));
        self::assertSame('text/plain', MediaType::parse(' text / plain ')?->toString());
    }
}
