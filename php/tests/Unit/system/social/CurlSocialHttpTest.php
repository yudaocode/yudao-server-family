<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\system\social\provider\CurlSocialHttp;
use app\system\social\provider\SocialHttpException;
use PHPUnit\Framework\TestCase;

/**
 * 社交平台请求的传输层（同 Go TestNetworkFailureAndNonJSON、TestRedirectsAreNotFollowed、TestNonSuccessStatusAndLargeBody）：
 * 本机起 php -S 当假平台。
 */
final class CurlSocialHttpTest extends TestCase
{
    /** @var resource|null */
    private static $server = null;
    private static string $base = '';

    public static function setUpBeforeClass(): void
    {
        $port = self::freePort();
        $router = __DIR__ . '/../../../fixtures/system/social/platform_router.php';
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
        self::fail('假平台没有启动');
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

    private static function failure(\Closure $call): SocialHttpException
    {
        try {
            $call();
        } catch (SocialHttpException $e) {
            return $e;
        }
        self::fail('应请求失败');
    }

    public function testSendsPlatformHostHeadersAndBodyAndReturnsStatus(): void
    {
        $headers = [['x-acs-dingtalk-access-token', 'AT'], ['Content-Type', 'application/json']];
        [$status, $text] = (new CurlSocialHttp())->request('POST', self::$base . '/v1.0/oauth2/userAccessToken?a=1', 'api.dingtalk.com', $headers, '{"k":"芋"}');
        self::assertSame(400, $status);
        $echo = json_decode($text, true, 512, JSON_THROW_ON_ERROR);
        // Host 头保留平台域名（改发到替身时）；不发 Expect；不看状态码
        self::assertSame([
            'method' => 'POST', 'uri' => '/v1.0/oauth2/userAccessToken?a=1', 'host' => 'api.dingtalk.com', 'type' => 'application/json',
            'token' => 'AT', 'expect' => null, 'body' => '{"k":"芋"}',
        ], $echo);
    }

    public function testRedirectsAreNotFollowed(): void
    {
        self::assertSame([302, 'moved'], (new CurlSocialHttp())->request('GET', self::$base . '/redirect', 'h', [], null));
    }

    public function testOversizedResponseIsRejected(): void
    {
        $e = self::failure(static fn() => (new CurlSocialHttp())->request('GET', self::$base . '/big', 'h', [], null));
        self::assertSame(SocialHttpException::TOO_LARGE, $e->getMessage());
    }

    public function testFailuresUseFixedCategoriesWithoutUrl(): void
    {
        $e = self::failure(static fn() => (new CurlSocialHttp(1, 1))->request('GET', self::$base . '/slow?secret=SECRET_123', 'h', [], null));
        self::assertSame('超时', $e->getMessage());
        $port = self::freePort();
        $e = self::failure(static fn() => (new CurlSocialHttp())->request('GET', 'http://127.0.0.1:' . $port . '/x?secret=SECRET_123', 'h', [], null));
        self::assertSame('连接被拒绝', $e->getMessage());
        self::assertNull($e->getPrevious());
        $e = self::failure(static fn() => (new CurlSocialHttp())->request('GET', 'file:///etc/passwd', 'h', [], null));
        self::assertSame('请求失败', $e->getMessage());
    }

    public function testProxyEnvironmentIsIgnored(): void
    {
        $saved = getenv('http_proxy');
        putenv('http_proxy=http://127.0.0.1:' . self::freePort());
        try {
            [$status] = (new CurlSocialHttp())->request('GET', self::$base . '/echo', 'h', [], null);
            self::assertSame(400, $status);
        } finally {
            putenv($saved === false ? 'http_proxy' : 'http_proxy=' . $saved);
        }
    }
}
