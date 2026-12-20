<?php

declare(strict_types=1);

namespace tests\Unit\framework\web;

use app\framework\common\exception\ServiceException;
use app\framework\db\Db;
use app\framework\web\json\Json;
use app\framework\web\json\JsonBody;
use app\framework\web\LocalDate;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class LocalDateTest extends TestCase
{
    /**
     * Java 实跑（tests/fixtures/framework/web/local_date/java.tsv）。
     *
     * @return iterable<string, array{string, string}>
     */
    public static function javaCases(): iterable
    {
        $lines = file(__DIR__ . '/../../../fixtures/framework/web/local_date/java.tsv', FILE_IGNORE_NEW_LINES);
        self::assertIsArray($lines);
        foreach ($lines as $index => $line) {
            if ($line === '' || str_starts_with($line, '#')) {
                continue;
            }
            [$input, $expected] = explode("\t", $line, 2);
            yield $index . ' ' . $input => [$input, $expected];
        }
    }

    #[DataProvider('javaCases')]
    public function testBindMatchesJava(string $input, string $expected): void
    {
        try {
            $date = JsonBody::bind(JsonBody::decode('application/json', '{"d":' . $input . '}'), ['d' => 'date'])['d'];
            self::assertTrue($date === null || $date instanceof LocalDate);
            $actual = $date === null ? 'NULL' : 'OK ' . $date->toString() . ' ' . json_encode(Json::normalize($date));
        } catch (ServiceException $e) {
            $actual = $e->errorCode . ' ' . $e->errorMsg;
        } catch (\RuntimeException) {
            $actual = '500';
        }
        self::assertSame(str_starts_with($expected, '500 ') ? '500' : $expected, $actual);
    }

    public function testEpochDayRoundTrip(): void
    {
        // 与 DateTimeImmutable 的公历换算逐日对照（含 1582 年前、公元前与闰年边界）
        $utc = new \DateTimeZone('UTC');
        foreach ([-719_528, -719_162, -141_428, -1, 0, 59, 60, 10_957, 11_016, 11_017, 2_932_896] as $day) {
            $date = LocalDate::ofEpochDay($day);
            self::assertNotNull($date);
            $expected = (new \DateTimeImmutable('@0'))->setTimezone($utc)->modify(($day >= 0 ? '+' : '') . $day . ' days');
            self::assertSame([(int) $expected->format('Y'), (int) $expected->format('n'), (int) $expected->format('j')], $date->jsonSerialize(), (string) $day);
        }
        self::assertSame('+999999999-12-31', LocalDate::ofEpochDay(LocalDate::MAX_EPOCH_DAY)?->toString());
        self::assertSame('-999999999-01-01', LocalDate::ofEpochDay(LocalDate::MIN_EPOCH_DAY)?->toString());
        self::assertNull(LocalDate::ofEpochDay(LocalDate::MAX_EPOCH_DAY + 1));
        self::assertNull(LocalDate::ofEpochDay(LocalDate::MIN_EPOCH_DAY - 1));
    }

    public function testParseAndToString(): void
    {
        foreach (['2000-01-02', '0000-02-29', '-0004-02-29', '-0001-12-31', '0999-01-01', '9999-12-31', '+10000-01-01'] as $text) {
            self::assertSame($text, LocalDate::parse($text)?->toString(), $text);
        }
        foreach (['-0000-01-01', '-0100-02-29', '1900-02-29', '+2000-01-02', '10000-01-01', '2000-1-02', '2000-01-02 ', '+12345678901-01-01'] as $text) {
            self::assertNull(LocalDate::parse($text), $text);
        }
        self::assertNull(LocalDate::of(2000, 13, 1));
        self::assertNull(LocalDate::of(2000, -1, 2));
    }

    public function testDatabaseColumn(): void
    {
        self::assertNull(Db::parseDate(null));
        self::assertSame([2000, 1, 2], Db::parseDate('2000-01-02')?->jsonSerialize());
        $this->expectException(\UnexpectedValueException::class);
        Db::parseDate('2000-01-02 00:00:00');
    }
}
