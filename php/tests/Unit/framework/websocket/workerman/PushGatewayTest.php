<?php

declare(strict_types=1);

namespace tests\Unit\framework\websocket\workerman;

use app\framework\common\enums\UserType;
use app\framework\security\LoginUser;
use app\framework\security\SecurityBackend;
use app\framework\websocket\workerman\PushGateway;
use PHPUnit\Framework\TestCase;
use Psr\Log\NullLogger;
use Workerman\Connection\TcpConnection;

final class PushGatewayTest extends TestCase
{
    /** SseHeartbeatScheduler：超过 3 个心跳周期没有写出过数据的连接直接断开，仍在写出的不受影响。 */
    public function testStalledSseConnectionIsDropped(): void
    {
        $gateway = new PushGateway($this->backend(), new NullLogger(), true, 1, 1000, []);
        $connection = $this->createStub(TcpConnection::class);
        $destroyed = 0;
        $connection->method('destroy')->willReturnCallback(static function () use (&$destroyed): void {
            ++$destroyed;
        });
        $gateway->onConnect($connection);
        $gateway->onMessage($connection, $this->head('/infra/sse/connect', true));
        $heartbeat = new \ReflectionMethod($gateway, 'heartbeat');

        usleep(10_000);
        $connection->bytesWritten = 100;
        $heartbeat->invoke($gateway);
        self::assertSame(0, $destroyed, '两次心跳之间写出过数据');
        usleep(10_000);
        $heartbeat->invoke($gateway);
        self::assertSame(1, $destroyed, '发送缓冲一直没有写出');
    }

    /** yudao.websocket.enable=false：/infra/ws 没有登记，匿名 401，已登录 404。 */
    public function testWebSocketDisabled(): void
    {
        $gateway = new PushGateway($this->backend(), new NullLogger(), false, 1000, 1000, [], webSocketEnabled: false);
        foreach ([[false, 401, '账号未登录'], [true, 404, '请求地址不存在:infra/ws']] as [$login, $code, $msg]) {
            $connection = $this->createStub(TcpConnection::class);
            $response = '';
            $connection->method('close')->willReturnCallback(static function (mixed $data) use (&$response): void {
                $response = is_string($data) ? $data : '';
            });
            $gateway->onConnect($connection);
            $gateway->onMessage($connection, $this->head('/infra/ws', $login));

            self::assertStringStartsWith('HTTP/1.1 200 ', $response);
            $body = json_decode(substr($response, (int) strpos($response, "\r\n\r\n") + 4), true);
            self::assertEquals(['code' => $code, 'data' => null, 'msg' => $msg], $body);
            $gateway->onClose($connection);
        }
    }

    private function backend(): SecurityBackend
    {
        $backend = $this->createStub(SecurityBackend::class);
        $backend->method('checkAccessToken')->willReturn(new LoginUser(1, UserType::ADMIN, 1, [], new \DateTimeImmutable('+1 hour'), []));

        return $backend;
    }

    private function head(string $path, bool $login): string
    {
        return "GET $path HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
            . 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' . "\r\n" . ($login ? "Authorization: Bearer token\r\n" : '') . "\r\n";
    }
}
