<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\web\JavaJson;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class JavaJsonTest extends TestCase
{
    /**
     * @return iterable<string, array{int, string}>
     */
    public static function integers(): iterable
    {
        yield '普通整数' => [1024, '1024'];
        yield '边界内最大' => [9007199254740990, '9007199254740990'];
        yield '等于边界输出字符串' => [9007199254740991, '"9007199254740991"'];
        yield '超出边界输出字符串' => [PHP_INT_MAX, '"9223372036854775807"'];
        yield '负边界内' => [-9007199254740990, '-9007199254740990'];
        yield '等于负边界' => [-9007199254740991, '"-9007199254740991"'];
    }

    #[DataProvider('integers')]
    public function testIntegerBoundary(int $value, string $expected): void
    {
        self::assertSame($expected, JavaJson::encode($value));
    }

    public function testTimeAsEpochMillis(): void
    {
        $time = new \DateTimeImmutable('2026-01-02 03:04:05.678', new \DateTimeZone('Asia/Shanghai'));

        self::assertSame('{"t":1767294245678}', JavaJson::encode(['t' => $time]));
    }

    public function testListMapNullAndUnicode(): void
    {
        $body = ['code' => 0, 'data' => ['list' => [], 'map' => new \stdClass(), 'name' => '芋道/源码', 'x' => null, 'f' => 1.0], 'msg' => ''];

        self::assertSame('{"code":0,"data":{"list":[],"map":{},"name":"芋道/源码","x":null,"f":1.0},"msg":""}', JavaJson::encode($body));
    }

    public function testNestedStdClassNormalized(): void
    {
        $object = new \stdClass();
        $object->id = PHP_INT_MAX;

        self::assertSame('[{"id":"9223372036854775807"}]', JavaJson::encode([$object]));
    }
}
