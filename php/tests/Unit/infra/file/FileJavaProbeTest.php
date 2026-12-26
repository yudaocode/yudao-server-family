<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\common\exception\ServiceException;
use app\framework\web\HttpUtils;
use app\infra\file\FilePathUtils;
use app\infra\file\FileTypeUtils;
use PHPUnit\Framework\TestCase;
use tests\Unit\infra\file\client\FileClientConfigTest;

/**
 * 文件名、路径、URL 编解码与下载文件名的 Java 实跑对照（同 Go `TestJavaProbe`）：期望来自 FileProbe.java 在 JDK 17.0.17、
 * hutool 5.8.48、Spring 6.2.19 上的实跑（tests/fixtures/infra/file/java_probe.jsonl，复制自
 * go/internal/infra/file/testdata，每行 [kind, input, Java 结果]）。parseDb、toBean 两类由 FileClientConfigTest 的
 * config_probe.jsonl 覆盖，这里跳过。
 */
final class FileJavaProbeTest extends TestCase
{
    private const string PROBE = __DIR__ . '/../../../fixtures/infra/file/java_probe.jsonl';

    /**
     * HttpUtils#removeUrlQuery 的补充样本，同一 JDK 与 hutool 实跑，格式相同；抛异常时结果为 ERR。
     */
    private const string URL_PROBE = __DIR__ . '/../../../fixtures/infra/file/url_probe.jsonl';

    public function testMatchesJava(): void
    {
        $lines = file(self::PROBE, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(452, $lines);
        $checked = 0;
        foreach ($lines as $line) {
            $item = json_decode($line, true, 4, JSON_THROW_ON_ERROR);
            self::assertIsArray($item);
            [$kind, $input, $want] = $item;
            self::assertIsString($kind);
            self::assertIsString($input);
            if ($kind === 'parseDb' || str_starts_with($kind, 'toBean:')) {
                continue;
            }
            self::assertSame($want, self::probe($kind, $input), $kind . '(' . json_encode($input, JSON_UNESCAPED_UNICODE) . ')');
            $checked++;
        }
        self::assertSame(379, $checked);
    }

    public function testRemoveUrlQueryMatchesJava(): void
    {
        $lines = file(self::URL_PROBE, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES);
        self::assertIsArray($lines);
        self::assertCount(257, $lines);
        foreach ($lines as $line) {
            $item = json_decode($line, true, 4, JSON_THROW_ON_ERROR);
            self::assertIsArray($item);
            [, $input, $want] = $item;
            self::assertIsString($input);
            try {
                $got = self::removeQuery($input);
            } catch (\RuntimeException) {
                $got = 'ERR';
            }
            self::assertSame($want, $got, $line);
        }
    }

    private static function probe(string $kind, string $input): string
    {
        return match ($kind) {
            'extName' => FilePathUtils::extName($input),
            'getName' => FilePathUtils::getName($input),
            'validFileName' => self::valid(static fn() => FilePathUtils::validateFileName($input)),
            'validPath' => self::valid(static fn() => FilePathUtils::validatePath($input)),
            'validDir' => FilePathUtils::isDirectoryValid($input) ? 'OK' : 'INVALID',
            'encodeSegment' => HttpUtils::encodePathSegment($input),
            'encodePath' => HttpUtils::encodeUrlPath($input),
            'decodePath' => self::decode($input),
            'removeQuery' => self::removeQuery($input),
            'fallback' => FileTypeUtils::fallbackFilename($input),
            'subAfterGet' => ($index = strpos($input, '/get/')) === false ? '' : substr($input, $index + 5),
            default => self::fail('未知的用例类型 ' . $kind),
        };
    }

    private static function valid(\Closure $check): string
    {
        try {
            $check();

            return 'OK';
        } catch (ServiceException) {
            return 'INVALID';
        }
    }

    private static function decode(string $input): string
    {
        try {
            return HttpUtils::decodeUrlPath($input);
        } catch (\InvalidArgumentException) {
            return 'ERR IllegalArgumentException';
        }
    }

    /**
     * 相对地址拼进程的工作目录（hutool 回退到 new File(url).toURI()）：期望值里探针的工作目录换成了 {workdir}。
     */
    private static function removeQuery(string $input): string
    {
        $got = HttpUtils::removeUrlQuery($input);
        $cwd = getcwd();
        self::assertIsString($cwd);
        $prefix = 'file:' . HttpUtils::encodeUrlPath($cwd) . '/';

        return str_starts_with($got, $prefix) ? 'file:{workdir}/' . substr($got, strlen($prefix)) : $got;
    }
}
