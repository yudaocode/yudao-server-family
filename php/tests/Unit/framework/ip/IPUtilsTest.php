<?php

declare(strict_types=1);

namespace tests\Unit\framework\ip;

use app\framework\ip\AreaUtils;
use app\framework\ip\IPUtils;
use app\framework\ip\XdbSearcher;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * IP 归属地与 Java 对照：fixtures 来自 Go `framework/ip/testdata`，java.tsv 是 Java 9be291b8 的 IPUtils#getAreaId 对
 * cases.tsv 每个输入的结果（OK 地区编号，或 ERR 异常类）。
 */
final class IPUtilsTest extends TestCase
{
    private const string FIXTURES = __DIR__ . '/../../../fixtures/framework/ip';

    private const string XDB = __DIR__ . '/../../../../app/framework/ip/ip2region.xdb';

    public function testJavaFixturesInFileMode(): void
    {
        $cases = self::javaCases();
        self::assertCount(196, $cases);
        foreach ($cases as $id => [$input, $want]) {
            self::assertSame($want, self::outcome(static fn(): int => IPUtils::getAreaId($input)), $id . ' ' . bin2hex($input));
        }
    }

    public function testJavaFixturesInBufferMode(): void
    {
        $buffer = file_get_contents(self::XDB);
        self::assertIsString($buffer);
        self::assertSame('9c9252d3640a37ce3a88070c0e21368bf98b17629177d593a4490055187dfda6', hash('sha256', $buffer));
        $searcher = XdbSearcher::newWithBuffer($buffer);
        foreach (self::javaCases() as $id => [$input, $want]) {
            $got = self::outcome(static function () use ($searcher, $input): int {
                $region = $searcher->search(IPUtils::checkIp(trim($input, "\x00..\x20")));
                self::assertNotNull($region);

                return IPUtils::parseJavaInt($region) ?? throw new \RuntimeException('For input string: "' . $region . '"');
            });
            self::assertSame($want, $got, $id);
        }
    }

    /**
     * 20 个边界输入（java.tsv 的 input-001..020）逐个写出期望值，便于阅读。
     */
    #[DataProvider('boundaryInputs')]
    public function testBoundaryInputs(string $input, string $want): void
    {
        self::assertSame($want, self::outcome(static fn(): int => IPUtils::getAreaId($input)));
    }

    /**
     * @return iterable<string, array{string, string}>
     */
    public static function boundaryInputs(): iterable
    {
        yield 'input-001 空格包围' => [' 127.0.0.1 ', 'OK 0'];
        yield 'input-002 制表符包围' => ["\t127.0.0.1\t", 'OK 0'];
        yield 'input-003 NBSP 不被 trim' => ["\u{a0}127.0.0.1\u{a0}", 'ERR NumberFormatException'];
        yield 'input-004 EM SPACE 不被 trim' => ["\u{2003}127.0.0.1\u{2003}", 'ERR NumberFormatException'];
        yield 'input-005 前导零' => ['001.002.003.004', 'OK 166'];
        yield 'input-006 正号' => ['+1.2.3.4', 'OK 166'];
        yield 'input-007 负数首段' => ['-1.2.3.4', 'OK 0'];
        yield 'input-008 负数末段' => ['1.2.3.-1', 'OK 0'];
        yield 'input-009 超过 255' => ['1.2.3.256', 'ERR Exception'];
        yield 'input-010 阿拉伯-印度数字' => ['١.٢.٣.٤', 'OK 166'];
        yield 'input-011 全角数字' => ['１.２.３.４', 'OK 166'];
        yield 'input-012 末尾一个点' => ['127.0.0.1.', 'OK 0'];
        yield 'input-013 末尾三个点' => ['127.0.0.1...', 'OK 0'];
        yield 'input-014 中间空段' => ['127..0.1', 'ERR NumberFormatException'];
        yield 'input-015 三段' => ['127.0.1', 'ERR Exception'];
        yield 'input-016 IPv6' => ['::1', 'ERR Exception'];
        yield 'input-017 IPv4 映射的 IPv6' => ['::ffff:127.0.0.1', 'ERR NumberFormatException'];
        yield 'input-018 字母' => ['a.b.c.d', 'ERR NumberFormatException'];
        yield 'input-019 空串' => ['', 'ERR Exception'];
        yield 'input-020 全是空格' => ['   ', 'ERR Exception'];
    }

    public function testBoundaryInputsMatchFixtures(): void
    {
        $cases = self::javaCases();
        foreach (self::boundaryInputs() as $name => [$input, $want]) {
            $id = substr($name, 0, 9);
            self::assertSame([$input, $want], $cases[$id], $name);
        }
    }

    public function testJavaDigitTable(): void
    {
        $lines = file(self::FIXTURES . '/digits-jdk17.txt', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertSame('count=370', array_pop($lines));
        // 文件列出各段 0 的码点（JDK 17 jshell 枚举 Character.digit(c, 10) == 0 的 BMP 字符）与数字总数
        $zeros = array_map(static fn(string $line): int => (int) hexdec($line), $lines);
        self::assertCount(37, $zeros);
        self::assertSame($zeros, IPUtils::JAVA_DIGIT_ZEROS);
        $digits = [];
        for ($cp = 0; $cp <= 0x10FFFF; ++$cp) {
            $digit = IPUtils::javaDigit($cp);
            if ($digit !== null) {
                $digits[] = $cp;
                self::assertSame($cp - $zeros[intdiv(count($digits) - 1, 10)], $digit);
            }
        }
        self::assertCount(370, $digits);
    }

    public function testParseJavaInt(): void
    {
        $ok = [
            '0' => 0, '-0' => 0, '+7' => 7, '007' => 7, '2147483647' => 2147483647, '-2147483648' => -2147483648,
            '٣' => 3, '１２' => 12, '+０' => 0, '00000000000000000002147483647' => 2147483647,
        ];
        foreach ($ok as $text => $want) {
            self::assertSame($want, IPUtils::parseJavaInt((string) $text), (string) $text);
        }
        foreach (['', '+', '-', '2147483648', '-2147483649', '1 ', ' 1', '1.0', '++1', '+-1', '𝟏', "\xff", '99999999999'] as $text) {
            self::assertNull(IPUtils::parseJavaInt($text), bin2hex($text));
        }
    }

    public function testErrorMessages(): void
    {
        self::assertSame('invalid ip address `127.0.1`', self::message(static fn(): int => IPUtils::getAreaId('127.0.1')));
        self::assertSame('ip part `256` should be less then 256', self::message(static fn(): int => IPUtils::getAreaId('1.2.3.256')));
        self::assertSame('For input string: "a"', self::message(static fn(): int => IPUtils::getAreaId('a.b.c.d')));
    }

    public function testGetAreaAndFormat(): void
    {
        self::assertSame('江苏省 南京市', AreaUtils::format(IPUtils::getAreaId('114.114.114.114')));
        self::assertSame('浙江省 杭州市', AreaUtils::format(IPUtils::getAreaId('223.5.5.5')));
        self::assertSame('美国', IPUtils::getArea('8.8.8.8')?->name);
        self::assertSame('上海市 上海市 静安区', AreaUtils::format(310106));
        self::assertSame('北京市 北京市 东城区', AreaUtils::format(110101));
        self::assertSame('北京市', AreaUtils::format(110000));
        self::assertSame('美国', AreaUtils::format(166));
        self::assertSame('中国', AreaUtils::format(1));
        self::assertSame('全球', AreaUtils::format(0));
        self::assertNull(AreaUtils::format(999999));
    }

    /**
     * @return array<string, array{string, string}> id => [输入, "OK 编号" 或 "ERR 异常类"]
     */
    private static function javaCases(): array
    {
        $inputs = [];
        foreach (self::tsv('cases.tsv') as [$id, $hex]) {
            $inputs[$id] = (string) hex2bin($hex);
        }
        $cases = [];
        foreach (self::tsv('java.tsv') as [$id, $kind, $value]) {
            $cases[$id] = [$inputs[$id], $kind . ' ' . $value];
        }
        self::assertSame(array_keys($inputs), array_keys($cases));

        return $cases;
    }

    /**
     * @return list<list<string>>
     */
    private static function tsv(string $name): array
    {
        $lines = file(self::FIXTURES . '/' . $name, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);

        return array_map(static fn(string $line): array => explode("\t", $line), $lines);
    }

    /**
     * 结果按 java.tsv 的写法：IP 不合法（checkIP 的 Exception）与数字解析失败（NumberFormatException）分开。
     *
     * @param \Closure(): int $call
     */
    private static function outcome(\Closure $call): string
    {
        try {
            return 'OK ' . $call();
        } catch (\RuntimeException $e) {
            $message = $e->getMessage();
            if (str_starts_with($message, 'invalid ip address') || str_starts_with($message, 'ip part')) {
                return 'ERR Exception';
            }
            if (str_starts_with($message, 'For input string') || str_ends_with($message, 'Cannot parse null string')) {
                return 'ERR NumberFormatException';
            }
            throw $e;
        }
    }

    /**
     * @param \Closure(): int $call
     */
    private static function message(\Closure $call): string
    {
        try {
            $call();
        } catch (\RuntimeException $e) {
            return $e->getMessage();
        }
        self::fail('期望异常');
    }
}
