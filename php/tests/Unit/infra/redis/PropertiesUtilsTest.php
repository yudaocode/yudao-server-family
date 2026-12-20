<?php

declare(strict_types=1);

namespace tests\Unit\infra\redis;

use app\infra\redis\PropertiesUtils;
use app\infra\redis\RedisMonitor;
use PHPUnit\Framework\TestCase;

/**
 * Properties#load 与遍历顺序对照 JDK 17.0.17 实跑（夹具取自 Go `framework/javaprops/testdata`，PropsProbe 按 entrySet
 * 顺序输出）：Redis 7.4、6.0 的 INFO 与 INFO commandstats 原文、语法边界，以及按 spread(hash) 构造的桶冲突（树化、表长
 * 不足 64 时的 tryPresize、TreeBin 拆分与退回链表、同键覆盖）。
 */
final class PropertiesUtilsTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../fixtures/infra/redis/javaprops';

    public function testMatchesJava(): void
    {
        $expected = self::readExpected();
        $files = glob(self::FIXTURES . '/inputs/*');
        self::assertIsArray($files);
        sort($files);
        self::assertCount(28, $files);
        self::assertCount(26, $expected);
        foreach ($files as $file) {
            $name = basename($file);
            $text = file_get_contents($file);
            self::assertIsString($text);
            $want = $expected[$name] ?? [];
            if (count($want) === 1 && $want[0][0] === '!ERROR') {
                try {
                    PropertiesUtils::load($text);
                    self::fail($name . ' 应报 Malformed \uxxxx encoding.');
                } catch (\InvalidArgumentException $e) {
                    self::assertSame('Malformed \uxxxx encoding.', $e->getMessage(), $name);
                }
                continue;
            }
            self::assertSame($want, PropertiesUtils::load($text), $name);
        }
    }

    /**
     * RedisConvert#build（同 Go TestBuildCommandStats）。
     */
    public function testBuildCommandStats(): void
    {
        self::assertSame([
            ['command' => 'client|setinfo', 'calls' => 2, 'usec' => 7],
            // Redis 6 没有 rejected_calls：usec 之后仍有逗号
            ['command' => 'get', 'calls' => 3, 'usec' => -1],
            // 没有 cmdstat_ 前缀时 command 为空串；usec= 取第一次出现（usec_per_call= 不算）
            ['command' => '', 'calls' => 1, 'usec' => 5],
            ['command' => 'x', 'calls' => 7, 'usec' => 0],
        ], RedisMonitor::buildCommandStats([
            ['cmdstat_client|setinfo', 'calls=2,usec=7,usec_per_call=3.50,rejected_calls=0,failed_calls=0'],
            ['cmdstat_get', 'calls=+3,usec=-1,usec_per_call=0.00'],
            ['other', 'usec_per_call=9,calls=1,usec=5,'],
            ['cmdstat_x', 'calls=007,usec=-0,'],
        ]));
        // 取不到（usec 之后没有逗号）、空串、非数字、溢出：NumberFormatException
        foreach (['calls=1,usec=2', 'calls=,usec=1,', 'calls=1x,usec=1,', 'calls=9223372036854775808,usec=1,', 'usec=1,', 'calls=+-1,usec=1,', 'calls=+,usec=1,'] as $value) {
            try {
                RedisMonitor::buildCommandStats([['cmdstat_x', $value]]);
                self::fail($value . ' 应失败');
            } catch (\InvalidArgumentException) {
                self::addToAssertionCount(1);
            }
        }
    }

    /**
     * @return array<string, list<array{0: string, 1: string}>>
     */
    private static function readExpected(): array
    {
        $lines = file(self::FIXTURES . '/expected.tsv', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        $result = [];
        foreach ($lines as $line) {
            $parts = explode("\t", $line, 3);
            self::assertCount(3, $parts, $line);
            self::assertNotSame('!ORDER', $parts[1], $parts[0] . '：Java forEach 与 entrySet 顺序不同');
            $result[$parts[0]][] = $parts[1] === '!ERROR' ? [$parts[1], $parts[2]] : [self::unescape($parts[1]), self::unescape($parts[2])];
        }

        return $result;
    }

    /**
     * 还原探针的转义：`\\` 与 `\uXXXX`（UTF-16 码元）。
     */
    private static function unescape(string $text): string
    {
        $units = [];
        $length = strlen($text);
        for ($i = 0; $i < $length; $i++) {
            if ($text[$i] !== '\\') {
                $units[] = ord($text[$i]);
                continue;
            }
            if ($text[$i + 1] === '\\') {
                $units[] = 0x5C;
                $i++;
                continue;
            }
            $units[] = (int) hexdec(substr($text, $i + 2, 4));
            $i += 5;
        }

        return $units === [] ? '' : mb_convert_encoding(pack('n*', ...$units), 'UTF-8', 'UTF-16BE');
    }
}
