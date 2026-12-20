<?php

declare(strict_types=1);

namespace tests\Unit\infra\file;

use app\infra\file\client\S3FileClient;
use GuzzleHttp\Psr7\FnStream;
use GuzzleHttp\Psr7\NoSeekStream;
use GuzzleHttp\Psr7\Stream;
use GuzzleHttp\Psr7\Utils;
use PHPUnit\Framework\TestCase;

/**
 * S3 下载把 SDK 响应体交给调用方（S3FileClient::bodyResource）：普通流直接交出底层 resource；装饰流复制到临时流，
 * 部分写入续写、写入失败与回到开头失败按读取失败抛出且关闭临时流；任何结局都关闭响应体或把它交给调用方。目标流用
 * 本地受控的流包装器（ControlledSink），不写真实磁盘、不访问网络。
 */
final class S3BodyResourceTest extends TestCase
{
    protected function setUp(): void
    {
        ControlledSink::register();
        ControlledSink::$maxPerWrite = PHP_INT_MAX;
        ControlledSink::$capacity = PHP_INT_MAX;
        ControlledSink::$seekable = true;
        ControlledSink::$open = 0;
    }

    public function testPlainStreamHandsOverUnderlyingResource(): void
    {
        $content = random_bytes(200_000);
        $body = Utils::streamFor($content);
        self::assertInstanceOf(Stream::class, $body);
        $body->seek(0, SEEK_END);
        $resource = S3FileClient::bodyResource($body);
        // 底层 resource 已交出：响应体不再持有，位置回到开头
        self::assertNull($body->detach());
        self::assertSame($content, stream_get_contents($resource));
        fclose($resource);
    }

    public function testEmptyPlainStream(): void
    {
        $resource = S3FileClient::bodyResource(Utils::streamFor(''));
        self::assertSame('', stream_get_contents($resource));
        fclose($resource);
    }

    public function testDecoratedStreamIsCopiedCompletely(): void
    {
        $content = random_bytes(300_000);
        $inner = Utils::streamFor($content);
        $closed = false;
        $body = FnStream::decorate(new NoSeekStream($inner), ['close' => static function () use ($inner, &$closed): void {
            $closed = true;
            $inner->close();
        }]);
        $resource = S3FileClient::bodyResource($body);
        self::assertTrue($closed, '复制完成后关闭响应体');
        self::assertSame($content, stream_get_contents($resource));
        fclose($resource);
    }

    public function testPartialWritesAreContinued(): void
    {
        ControlledSink::$maxPerWrite = 1000;
        $content = random_bytes(70_000);
        $resource = S3FileClient::bodyResource(new NoSeekStream(Utils::streamFor($content)), ControlledSink::open());
        self::assertSame($content, stream_get_contents($resource));
        fclose($resource);
        self::assertSame(0, ControlledSink::$open);
    }

    public function testWriteFailureClosesBothStreams(): void
    {
        ControlledSink::$capacity = 100_000;
        [$body, $closed] = self::trackedBody(random_bytes(150_000));
        self::assertFailure('写入临时流失败', static fn() => S3FileClient::bodyResource($body, ControlledSink::open()));
        self::assertTrue($closed->value);
        self::assertSame(0, ControlledSink::$open, '临时流已关闭');
    }

    public function testRewindFailureClosesBothStreams(): void
    {
        ControlledSink::$seekable = false;
        [$body, $closed] = self::trackedBody('abc');
        self::assertFailure('临时流无法回到开头', static fn() => S3FileClient::bodyResource($body, ControlledSink::open()));
        self::assertTrue($closed->value);
        self::assertSame(0, ControlledSink::$open);
    }

    public function testReadFailureClosesBothStreams(): void
    {
        $chunks = ['first', null];
        $closed = new \stdClass();
        $closed->value = false;
        $body = new FnStream([
            'isSeekable' => static fn(): bool => false,
            'eof' => static fn(): bool => false,
            'read' => static function () use (&$chunks): string {
                $chunk = array_shift($chunks);

                return $chunk ?? throw new \RuntimeException('connection reset');
            },
            'close' => static function () use ($closed): void {
                $closed->value = true;
            },
        ]);
        self::assertFailure('connection reset', static fn() => S3FileClient::bodyResource($body, ControlledSink::open()));
        self::assertTrue($closed->value);
        self::assertSame(0, ControlledSink::$open);
    }

    public function testStalledReadIsRejected(): void
    {
        $body = new FnStream([
            'isSeekable' => static fn(): bool => false,
            'eof' => static fn(): bool => false,
            'read' => static fn(): string => '',
            'close' => static function (): void {},
        ]);
        self::assertFailure('响应体读取中断', static fn() => S3FileClient::bodyResource($body, ControlledSink::open()));
        self::assertSame(0, ControlledSink::$open);
    }

    /**
     * @return array{0: NoSeekStream, 1: \stdClass}
     */
    private static function trackedBody(string $content): array
    {
        $closed = new \stdClass();
        $closed->value = false;
        $inner = Utils::streamFor($content);
        $body = new NoSeekStream(FnStream::decorate($inner, ['close' => static function () use ($inner, $closed): void {
            $closed->value = true;
            $inner->close();
        }]));

        return [$body, $closed];
    }

    /**
     * @param \Closure(): mixed $action
     */
    private static function assertFailure(string $message, \Closure $action): void
    {
        try {
            $action();
            self::fail('应抛出异常');
        } catch (\RuntimeException $e) {
            self::assertStringContainsString($message, $e->getMessage());
        }
    }
}

/**
 * 受控的写入目标：每次最多接收 maxPerWrite 字节、累计超过 capacity 后不再接收（写入返回 0）、seekable 为 false 时
 * 回到开头失败。数据只在内存里。
 */
final class ControlledSink
{
    public static int $maxPerWrite = PHP_INT_MAX;
    public static int $capacity = PHP_INT_MAX;
    public static bool $seekable = true;
    public static int $open = 0;

    /** @var resource|null */
    public $context;

    private string $data = '';
    private int $position = 0;

    public static function register(): void
    {
        if (!in_array('it-sink', stream_get_wrappers(), true)) {
            stream_wrapper_register('it-sink', self::class);
        }
    }

    /**
     * @return resource
     */
    public static function open(): mixed
    {
        $stream = fopen('it-sink://target', 'w+b');
        TestCase::assertIsResource($stream);

        return $stream;
    }

    public function stream_open(string $path, string $mode, int $options, ?string &$openedPath): bool
    {
        ++self::$open;

        return true;
    }

    public function stream_write(string $data): int
    {
        $room = max(0, self::$capacity - strlen($this->data));
        $accepted = substr($data, 0, min(strlen($data), self::$maxPerWrite, $room));
        $this->data .= $accepted;
        $this->position = strlen($this->data);

        return strlen($accepted);
    }

    public function stream_read(int $count): string
    {
        $chunk = substr($this->data, $this->position, $count);
        $this->position += strlen($chunk);

        return $chunk;
    }

    public function stream_eof(): bool
    {
        return $this->position >= strlen($this->data);
    }

    public function stream_seek(int $offset, int $whence): bool
    {
        if (!self::$seekable || $whence !== SEEK_SET) {
            return false;
        }
        $this->position = $offset;

        return true;
    }

    public function stream_tell(): int
    {
        return $this->position;
    }

    public function stream_close(): void
    {
        --self::$open;
    }

    /**
     * @return array<string, int>
     */
    public function stream_stat(): array
    {
        return ['size' => strlen($this->data)];
    }
}
