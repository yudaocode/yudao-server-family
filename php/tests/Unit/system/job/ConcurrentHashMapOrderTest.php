<?php

declare(strict_types=1);

namespace tests\Unit\system\job;

use app\system\job\ConcurrentHashMapOrder;
use app\system\job\DemoJob;
use PHPUnit\Framework\TestCase;

final class ConcurrentHashMapOrderTest extends TestCase
{
    /**
     * 对照 JDK 17 实跑（夹具取自 Go `system/job/testdata/chm_order.tsv`，由 ChmOrder.java 按编号升序放入
     * `new ConcurrentHashMap<Long, ?>()` 后记录 keySet 顺序），600 组逐条一致。
     */
    public function testMatchesJava(): void
    {
        $lines = file(__DIR__ . '/../../../fixtures/system/job/chm_order.tsv', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        $parse = static fn(string $text): array => array_map(intval(...), preg_split('/\s+/', trim($text), -1, PREG_SPLIT_NO_EMPTY) ?: []);
        $mismatched = [];
        foreach ($lines as $number => $line) {
            [$in, $out] = explode("\t", $line, 2);
            if (ConcurrentHashMapOrder::of($parse($in)) !== $parse($out)) {
                $mismatched[] = $number + 1;
            }
        }
        self::assertCount(600, $lines);
        self::assertSame([], $mismatched);
    }

    public function testLongHashCode(): void
    {
        // Long#hashCode 再 spread：高 32 位参与，负数取补码，结果只留 31 位
        self::assertSame(1, ConcurrentHashMapOrder::spread(1));
        self::assertSame(1, ConcurrentHashMapOrder::spread(1 << 32));
        self::assertSame(0, ConcurrentHashMapOrder::spread(-1));
        self::assertSame(0x7FFF_8000, ConcurrentHashMapOrder::spread(0x7FFF_FFFF));
    }

    public function testDemoJobJson(): void
    {
        // 16 个桶：1、121、122、173 分在 1、9、10、13 号桶；键写成字符串，值按 JSON 转义（中文与斜杠不转义）
        self::assertSame(
            '{"1":"用户数量：3","121":"用户数量：0","122":"带\"引号\\\\与/斜杠","173":"用户数量：1"}',
            DemoJob::toJson([173 => '用户数量：1', 1 => '用户数量：3', 121 => '用户数量：0', 122 => '带"引号\\与/斜杠']),
        );
        // 同桶（1 与 17）按放入的先后；扩容（第 12 个键）后桶内顺序按 transfer 搬迁
        self::assertSame('{"1":"a","17":"b"}', DemoJob::toJson([1 => 'a', 17 => 'b']));
        self::assertSame('{"17":"b","1":"a"}', DemoJob::toJson([17 => 'b', 1 => 'a']));
    }
}
