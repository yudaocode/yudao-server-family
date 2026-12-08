<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\system\sms\client\ChannelException;
use app\system\sms\client\CurlSmsHttp;
use PHPUnit\Framework\TestCase;

/**
 * 渠道请求的传输层（同 Go TestTransportFailuresUseFixedTextWithoutURL 等）：本机起 php -S 当假渠道。
 */
final class CurlSmsHttpTest extends TestCase
{
    /** @var resource|null */
    private static $server = null;
    private static string $base = '';

    public static function setUpBeforeClass(): void
    {
        $port = self::freePort();
        $router = __DIR__ . '/../../../fixtures/system/sms/channel_router.php';
        $process = proc_open([PHP_BINARY, '-S', '127.0.0.1:' . $port, $router], [0 => ['file', '/dev/null', 'r'], 1 => ['file', '/dev/null', 'w'], 2 => ['file', '/dev/null', 'w']], $pipes);
        self::assertIsResource($process);
        self::$server = $process;
        self::$base = 'http://127.0.0.1:' . $port;
        for ($i = 0; $i < 100; ++$i) {
            $socket = @stream_socket_client('tcp://127.0.0.1:' . $port, $errno, $error, 0.1);
            if ($socket !== false) {
                fclose($socket);

                return;
            }
            usleep(50_000);
        }
        self::fail('假渠道没有启动');
    }

    public static function tearDownAfterClass(): void
    {
        if (self::$server !== null) {
            proc_terminate(self::$server);
            proc_close(self::$server);
            self::$server = null;
        }
    }

    private static function freePort(): int
    {
        $socket = stream_socket_server('tcp://127.0.0.1:0');
        self::assertIsResource($socket);
        $name = (string) stream_socket_get_name($socket, false);
        fclose($socket);

        return (int) substr($name, (int) strrpos($name, ':') + 1);
    }

    private static function failure(\Closure $call): ChannelException
    {
        try {
            $call();
        } catch (ChannelException $e) {
            return $e;
        }
        self::fail('应请求失败');
    }

    public function testSendsBodyAndHeadersAndIgnoresStatus(): void
    {
        $text = (new CurlSmsHttp())->request('POST', self::$base . '/echo?a=1', 'example.com', [['HOST', 'example.com'], ['Content-Type', 'application/json']], '{"k":"芋"}');
        $echo = json_decode($text, true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($echo);
        // 不看响应状态码（500 照常返回响应体）；Host 头由地址决定；不发 Expect
        self::assertSame(['method' => 'POST', 'host' => '127.0.0.1:' . parse_url(self::$base, PHP_URL_PORT), 'type' => 'application/json', 'expect' => null, 'body' => '{"k":"芋"}'], $echo);

        $text = (new CurlSmsHttp())->request('GET', self::$base . '/echo', 'example.com', [], null);
        $echo = json_decode($text, true, 512, JSON_THROW_ON_ERROR);
        self::assertIsArray($echo);
        self::assertSame(['GET', ''], [$echo['method'], $echo['body']]);
    }

    public function testRedirectsAreNotFollowed(): void
    {
        self::assertSame('<html>moved</html>', (new CurlSmsHttp())->request('POST', self::$base . '/redirect', 'h', [], ''));
    }

    public function testOversizedResponseIsRejected(): void
    {
        $e = self::failure(static fn() => (new CurlSmsHttp())->request('GET', self::$base . '/big', 'h', [], null));
        self::assertSame(ChannelException::READ, $e->getMessage());
    }

    public function testTimeoutUsesFixedText(): void
    {
        $e = self::failure(static fn() => (new CurlSmsHttp(1, 1))->request('GET', self::$base . '/slow?access_token=SECRET_TOKEN_123', 'h', [], null));
        self::assertSame(ChannelException::TIMEOUT, $e->getMessage());
        self::assertTrue($e->timeout);
    }

    public function testConnectFailureUsesFixedTextWithoutUrl(): void
    {
        $port = self::freePort();
        $e = self::failure(static fn() => (new CurlSmsHttp())->request('POST', 'http://127.0.0.1:' . $port . '/robot/send?access_token=SECRET_TOKEN_123', 'h', [], '{}'));
        self::assertSame(ChannelException::CONNECT, $e->getMessage());
        self::assertFalse($e->timeout);
        self::assertNull($e->getPrevious());
    }

    public function testOnlyHttpAndHttps(): void
    {
        $e = self::failure(static fn() => (new CurlSmsHttp())->request('GET', 'file:///etc/passwd', 'h', [], null));
        self::assertSame(ChannelException::REQUEST, $e->getMessage());
    }
}
