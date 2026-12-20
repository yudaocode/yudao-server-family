<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\framework\common\exception\ServiceException;
use app\infra\file\FilePathUtils;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/**
 * Java FilePathUtils 与 hutool FileUtil.getName 的规则。
 */
final class FilePathUtilsTest extends TestCase
{
    /**
     * @return iterable<string, array{string, bool}>
     */
    public static function paths(): iterable
    {
        foreach (['a.txt', 'public/a.jpg', '2024/01/中文 名.png', 'a..b/c', '.hidden/x', '...', '1:b', '-:x', "\u{1F600}:x", 'a/b:c'] as $path) {
            yield 'ok ' . $path => [$path, true];
        }
        foreach (['', '/a', '\\a', 'a\\b', "a\0b", 'C:/x', 'c:', 'é:x', '中:x', 'a//b', 'a/', './a', 'a/./b', '../a', 'a/..', '.', '..', "\xff", "a/\xc3"] as $path) {
            yield 'bad ' . bin2hex($path) => [$path, false];
        }
    }

    #[DataProvider('paths')]
    public function testIsPathValid(string $path, bool $valid): void
    {
        self::assertSame($valid, FilePathUtils::isPathValid($path));
        if ($valid) {
            self::assertSame($path, FilePathUtils::validatePath($path));
        } else {
            self::assertPathInvalid(static fn(): string => FilePathUtils::validatePath($path));
        }
    }

    public function testValidatePathRejectsNull(): void
    {
        self::assertPathInvalid(static fn(): string => FilePathUtils::validatePath(null));
    }

    public function testValidateFileName(): void
    {
        self::assertSame('', FilePathUtils::validateFileName(''));
        self::assertSame('a b.txt', FilePathUtils::validateFileName('a b.txt'));
        foreach (['a/b.txt', '..', '.', '/a', 'a\\b', 'C:x'] as $name) {
            self::assertPathInvalid(static fn(): string => FilePathUtils::validateFileName($name));
        }
    }

    public function testIsDirectoryValid(): void
    {
        self::assertTrue(FilePathUtils::isDirectoryValid(null));
        self::assertTrue(FilePathUtils::isDirectoryValid(''));
        self::assertTrue(FilePathUtils::isDirectoryValid('a/b'));
        self::assertFalse(FilePathUtils::isDirectoryValid('a/../b'));
        self::assertFalse(FilePathUtils::isDirectoryValid('/a'));
    }

    public function testGetName(): void
    {
        $cases = ['a/b/c.txt' => 'c.txt', 'a/b/' => 'b', 'a\\b' => 'b', 'c.txt' => 'c.txt', '/' => '', '' => '', 'a//' => ''];
        foreach ($cases as $path => $name) {
            self::assertSame($name, FilePathUtils::getName((string) $path), (string) $path);
        }
    }

    /**
     * @param \Closure(): string $call
     */
    private static function assertPathInvalid(\Closure $call): void
    {
        try {
            $call();
            self::fail('应报文件路径不正确');
        } catch (ServiceException $e) {
            self::assertSame([1_001_003_003, '文件路径不正确'], [$e->errorCode, $e->errorMsg]);
        }
    }
}
