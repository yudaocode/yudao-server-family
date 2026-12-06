<?php

declare(strict_types=1);

namespace tests\Unit\framework\db;

use app\framework\db\JsonLongSet;
use PHPUnit\Framework\TestCase;

/**
 * Java `new HashSet<Long>()` 的遍历顺序：桶下标 `(h ^ h >>> 16) & (容量-1)`，h 为 Long#hashCode；同桶按插入顺序；
 * 超过 0.75 负载时扩容。
 */
final class JsonLongSetTest extends TestCase
{
    public function testHashSetOrder(): void
    {
        self::assertSame([16, 2, 3], JsonLongSet::hashSetOrder([16, 3, 2]));
        // 同桶（1、17、33 都落在 1 号桶）按插入顺序
        self::assertSame([17, 1, 33], JsonLongSet::hashSetOrder([17, 1, 33]));
        // 65536 的 hash 扰动后是 65537，落在 1 号桶
        self::assertSame([0, 65536], JsonLongSet::hashSetOrder([65536, 0]));
        // 超过 32 位：Long#hashCode 是高低 32 位异或
        self::assertSame([4294967297, 4294967296, 2], JsonLongSet::hashSetOrder([4294967296, 4294967297, 2]));
        self::assertSame([3, 5], JsonLongSet::hashSetOrder([5, 5, 3]));
        // 12 个元素容量 16：16 落在 0 号桶排第一；13 个元素扩到 32：16 落在 16 号桶
        self::assertSame([16, ...range(1, 11)], JsonLongSet::hashSetOrder([...range(1, 11), 16]));
        self::assertSame([...range(1, 12), 16], JsonLongSet::hashSetOrder([...range(1, 12), 16]));
    }

    public function testDecodeAndEncode(): void
    {
        self::assertNull(JsonLongSet::decode(null));
        self::assertNull(JsonLongSet::decode(" \t"));
        self::assertSame([], JsonLongSet::decode('[]'));
        self::assertSame([16, 2], JsonLongSet::decode('[2,null,16,2]'));
        self::assertNull(JsonLongSet::encode(null));
        self::assertSame('[16,2,3]', JsonLongSet::encode([3, 2, 16]));
        $this->expectException(\UnexpectedValueException::class);
        JsonLongSet::decode('1');
    }

    public function testKeepNullMember(): void
    {
        // HashMap#hash(null) = 0：null 落在 0 号桶，同桶按插入顺序；重复的 null 只留一个
        self::assertSame([null, 16, 1], JsonLongSet::hashSetOrder([1, null, 16]));
        self::assertSame([16, null, 1], JsonLongSet::hashSetOrder([16, 1, null, null]));
        self::assertSame([null, 16, 2], JsonLongSet::decodeKeepNull('[2,null,16,2]'));
        self::assertSame([null], JsonLongSet::decodeKeepNull('[null]'));
        self::assertNull(JsonLongSet::decodeKeepNull(''));
        // 不保留 null 的 decode 行为不变
        self::assertSame([16, 2], JsonLongSet::decode('[2,null,16,2]'));
    }
}
