<?php

declare(strict_types=1);

namespace tests\Unit\framework\excel;

use app\framework\excel\JavaNumbers;
use PHPUnit\Framework\TestCase;

final class JavaNumbersTest extends TestCase
{
    public function testParseLong(): void
    {
        self::assertSame(9007199254740993, JavaNumbers::parseLong('9007199254740993'));
        self::assertSame(PHP_INT_MAX, JavaNumbers::parseLong('9223372036854775807'));
        self::assertSame(PHP_INT_MIN, JavaNumbers::parseLong('-9223372036854775808'));
        self::assertNull(JavaNumbers::parseLong('9223372036854775808'));
        self::assertNull(JavaNumbers::parseLong('-9223372036854775809'));
        self::assertSame(7, JavaNumbers::parseLong('+007'));
        self::assertSame(0, JavaNumbers::parseLong('-0'));
        foreach (['', '-', '1.5', ' 1', '1 ', '1e3', "1\n"] as $bad) {
            self::assertNull(JavaNumbers::parseLong($bad), $bad);
        }
    }

    public function testParseInt(): void
    {
        self::assertSame(2147483647, JavaNumbers::parseInt('2147483647'));
        self::assertSame(-2147483648, JavaNumbers::parseInt('-2147483648'));
        self::assertNull(JavaNumbers::parseInt('2147483648'));
    }

    public function testPlainString(): void
    {
        self::assertSame('19', JavaNumbers::plainString('1.9E1'));
        self::assertSame('0.000123', JavaNumbers::plainString('0.000123'));
        self::assertSame('1.50', JavaNumbers::plainString('1.50'));
        self::assertSame('1200', JavaNumbers::plainString('1.2E3'));
        self::assertSame('0', JavaNumbers::plainString('-0.0E3'));
        self::assertSame('-12', JavaNumbers::plainString('-12'));
        self::assertSame('abc', JavaNumbers::plainString('abc'));
    }

    public function testLongValue(): void
    {
        self::assertSame(19, JavaNumbers::longValue('1.9E1'));
        self::assertSame(1, JavaNumbers::longValue('1.99'));
        self::assertSame(-1, JavaNumbers::longValue('-1.99'));
        self::assertSame(1200, JavaNumbers::longValue('1.2E3'));
        self::assertSame(0, JavaNumbers::longValue('0.000123'));
        self::assertSame(9007199254740993, JavaNumbers::longValue('9007199254740993'));
        // 超出 64 位：取低 64 位（2^64 → 0，2^64 + 5 → 5，2^63 → Long.MIN_VALUE）
        self::assertSame(0, JavaNumbers::longValue('18446744073709551616'));
        self::assertSame(5, JavaNumbers::longValue('18446744073709551621'));
        self::assertSame(PHP_INT_MIN, JavaNumbers::longValue('9223372036854775808'));
        self::assertNull(JavaNumbers::longValue('abc'));
    }

    public function testIsDecimal(): void
    {
        self::assertTrue(JavaNumbers::isDecimal('1.9E1'));
        self::assertTrue(JavaNumbers::isDecimal('.5'));
        self::assertFalse(JavaNumbers::isDecimal('.'));
        self::assertFalse(JavaNumbers::isDecimal('NaN'));
        self::assertFalse(JavaNumbers::isDecimal('1e999999'));
    }
}
