<?php

declare(strict_types=1);

namespace tests\Unit\infra\file\client;

use app\framework\common\exception\ServiceException;
use app\infra\file\client\LocalFileClient;
use PHPUnit\Framework\TestCase;

/**
 * Java LocalFileClient 的写入、覆盖、删除与读取，以及 PHP 的防御性收紧：经符号链接走出 basePath 的读写按系统异常拒绝。
 * 只在本用例的临时目录里操作。
 */
final class LocalFileClientTest extends TestCase
{
    private string $root;

    protected function setUp(): void
    {
        $this->root = sys_get_temp_dir() . '/yudao-local-file-' . bin2hex(random_bytes(6));
        self::assertTrue(mkdir($this->root . '/outside', 0o755, true));
    }

    protected function tearDown(): void
    {
        self::removeTree($this->root);
    }

    public function testUploadCreatesParentsAndOverwrites(): void
    {
        $client = new LocalFileClient(5, $this->root . '/base', 'http://h');
        self::assertSame(5, $client->id());
        $url = $client->upload("a\0b", 'x y/中.txt', 'text/plain', 1);
        self::assertSame('http://h/admin-api/infra/file/5/get/x%20y/%E4%B8%AD.txt', $url);
        self::assertSame("a\0b", file_get_contents($this->root . '/base/x y/中.txt'));
        $client->upload('second', 'x y/中.txt', 'text/plain', 1);
        self::assertSame('second', file_get_contents($this->root . '/base/x y/中.txt'));
        // 先写临时文件再改名：没有留下 .upload.*.tmp
        self::assertSame(['中.txt'], array_values(array_diff((array) scandir($this->root . '/base/x y'), ['.', '..'])));
        // 空内容
        $client->upload('', 'empty', 'text/plain', null);
        self::assertSame('', file_get_contents($this->root . '/base/empty'));
    }

    public function testBaseIsAbsoluteAndNormalized(): void
    {
        $cwd = getcwd();
        self::assertIsString($cwd);
        self::assertSame(rtrim($cwd, '/') . '/y/z', (new LocalFileClient(1, 'x/../y/./z/', null))->base());
        self::assertSame('/a/c', (new LocalFileClient(1, '/a//b/../c', null))->base());
    }

    public function testInvalidPathRejectedBeforeTouchingDisk(): void
    {
        $client = new LocalFileClient(5, $this->root . '/base', null);
        foreach (['../outside/x', '/x', 'a/../../x', ''] as $path) {
            foreach ([
                static fn(): mixed => $client->upload('x', $path, 'text/plain', 1),
                static fn(): mixed => $client->open($path),
                static function () use ($client, $path): void {
                    $client->delete($path);
                },
            ] as $call) {
                try {
                    $call();
                    self::fail('应报文件路径不正确：' . $path);
                } catch (ServiceException $e) {
                    self::assertSame(1_001_003_003, $e->errorCode);
                }
            }
        }
        self::assertDirectoryDoesNotExist($this->root . '/base');
        self::assertSame([], array_values(array_diff((array) scandir($this->root . '/outside'), ['.', '..'])));
    }

    public function testDelete(): void
    {
        $client = new LocalFileClient(5, $this->root . '/base', null);
        $client->upload('1', 'a/b.txt', 'text/plain', 1);
        $client->upload('2', 'd/e/f.txt', 'text/plain', 1);
        $client->delete('a/b.txt');
        self::assertFileDoesNotExist($this->root . '/base/a/b.txt');
        self::assertDirectoryExists($this->root . '/base/a');
        // 目录递归删除；不存在（含父目录不存在）时不报错
        $client->delete('d');
        self::assertDirectoryDoesNotExist($this->root . '/base/d');
        $client->delete('a/b.txt');
        $client->delete('missing/x');
        // 指向外部的符号链接：只删链接本身
        file_put_contents($this->root . '/outside/keep.txt', 'k');
        self::assertTrue(symlink($this->root . '/outside', $this->root . '/base/link'));
        $client->delete('link');
        self::assertFalse(is_link($this->root . '/base/link'));
        self::assertSame('k', file_get_contents($this->root . '/outside/keep.txt'));
    }

    public function testOpen(): void
    {
        $client = new LocalFileClient(5, $this->root . '/base', null);
        $client->upload("\x00\xff", 'a/b.bin', 'application/octet-stream', 1);
        $stream = $client->open('a/b.bin');
        self::assertIsResource($stream);
        self::assertSame("\x00\xff", stream_get_contents($stream));
        fclose($stream);
        // 目录、不存在：null（LocalFileClient#getStream）
        self::assertNull($client->open('a'));
        self::assertNull($client->open('a/missing'));
        self::assertNull((new LocalFileClient(5, $this->root . '/none', null))->open('a'));
        // basePath 之内的符号链接照常可读
        self::assertTrue(symlink($this->root . '/base/a/b.bin', $this->root . '/base/alias'));
        $stream = $client->open('alias');
        self::assertIsResource($stream);
        fclose($stream);
    }

    public function testSymlinkOutsideBaseRejected(): void
    {
        $client = new LocalFileClient(5, $this->root . '/base', null);
        $client->upload('1', 'keep.txt', 'text/plain', 1);
        file_put_contents($this->root . '/outside/secret.txt', 's');
        self::assertTrue(symlink($this->root . '/outside', $this->root . '/base/link'));
        self::assertTrue(symlink($this->root . '/outside/secret.txt', $this->root . '/base/file-link'));
        foreach ([
            static fn(): mixed => $client->upload('x', 'link/new.txt', 'text/plain', 1),
            static fn(): mixed => $client->upload('x', 'link/sub/new.txt', 'text/plain', 1),
            static fn(): mixed => $client->open('link/secret.txt'),
            static fn(): mixed => $client->open('file-link'),
            static function () use ($client): void {
                $client->delete('link/secret.txt');
            },
        ] as $index => $call) {
            try {
                $call();
                self::fail('经符号链接走出 basePath 应拒绝：#' . $index);
            } catch (ServiceException $e) {
                self::fail('应按系统异常，得到业务异常 ' . $e->errorMsg);
            } catch (\RuntimeException) {
                $this->addToAssertionCount(1);
            }
        }
        // 外部目录没有被写入、建目录或删除
        self::assertSame(['secret.txt'], array_values(array_diff((array) scandir($this->root . '/outside'), ['.', '..'])));
        self::assertSame('s', file_get_contents($this->root . '/outside/secret.txt'));
    }

    public function testBasePathOccupiedByFile(): void
    {
        file_put_contents($this->root . '/occupied', 'x');
        $client = new LocalFileClient(5, $this->root . '/occupied', null);
        $this->expectException(\RuntimeException::class);
        $client->upload('x', 'a/b.txt', 'text/plain', 1);
    }

    private static function removeTree(string $path): void
    {
        if (is_link($path) || is_file($path)) {
            unlink($path);

            return;
        }
        if (!is_dir($path)) {
            return;
        }
        foreach (array_diff((array) scandir($path), ['.', '..']) as $entry) {
            self::removeTree($path . '/' . $entry);
        }
        rmdir($path);
    }
}
