<?php

declare(strict_types=1);

namespace tests\Unit\framework\mq;

use app\framework\mq\RocketBroadcast;
use PHPUnit\Framework\TestCase;

final class RocketBroadcastTest extends TestCase
{
    public function testPullsEveryQueueFromItsOwnEndOffset(): void
    {
        $pair = stream_socket_pair(STREAM_PF_UNIX, STREAM_SOCK_STREAM, 0);
        self::assertIsArray($pair);
        [$client, $broker] = $pair;
        $bus = new RocketBroadcast('test', 'test-topic', 'test-group');
        (new \ReflectionProperty($bus, 'connections'))->setValue($bus, ['test' => $client]);

        // 用一个本地流依次应答路由、两个队列的末尾位置、两次拉取。
        $route = '{"brokerDatas":[{"brokerName":"b","brokerAddrs":{0:"test"}}],"queueDatas":[{"brokerName":"b","perm":6,"readQueueNums":2}]}';
        fwrite($broker, self::response(1, [], $route));
        fwrite($broker, self::response(2, ['offset' => '11']));
        fwrite($broker, self::response(3, ['offset' => '23']));
        fwrite($broker, self::response(4, ['nextBeginOffset' => '13'], self::record('first') . self::record('second')));
        fwrite($broker, self::response(5, ['nextBeginOffset' => '24'], self::record('third', true)));

        $received = [];
        $done = new \RuntimeException();
        try {
            $bus->subscribe(static function (string $body) use (&$received, $done): void {
                $received[] = $body;
                if (count($received) === 3) {
                    throw $done;
                }
            });
        } catch (\RuntimeException $error) {
            self::assertSame($done, $error);
        }
        self::assertSame(['first', 'second', 'third'], $received);
        stream_set_blocking($broker, false);
        $requests = stream_get_contents($broker);
        self::assertIsString($requests);
        self::assertStringContainsString('"queueId":"0","queueOffset":"11"', $requests);
        self::assertStringContainsString('"queueId":"1","queueOffset":"23"', $requests);
    }

    /** 空闲期间被服务端关闭、或空闲过久可能已失联的连接，在发送前换新，消息只写出一次。 */
    public function testPublishReplacesStaleConnection(): void
    {
        foreach (['closed', 'idle'] as $case) {
            $server = stream_socket_server('tcp://127.0.0.1:0');
            self::assertIsResource($server);
            $address = (string) stream_socket_get_name($server, false);
            $stale = stream_socket_client('tcp://' . $address);
            $staleServer = stream_socket_accept($server, 5);
            self::assertIsResource($stale);
            self::assertIsResource($staleServer);
            $bus = new RocketBroadcast('unused', 'test-topic', 'test-group');
            (new \ReflectionProperty($bus, 'connections'))->setValue($bus, [$address => $stale]);
            (new \ReflectionProperty($bus, 'queues'))->setValue($bus, ['b:0' => [$address, 0]]);
            (new \ReflectionProperty($bus, 'refreshAt'))->setValue($bus, time() + 30);
            (new \ReflectionProperty($bus, 'usedAt'))->setValue($bus, [$address => hrtime()[0] - ($case === 'idle' ? 60 : 0)]);
            if ($case === 'closed') {
                fclose($staleServer);
                usleep(50_000);
            }

            // publish 同步等应答，由子进程在新连接上应答一次并记下收到的请求。
            $pid = pcntl_fork();
            if ($pid === 0) {
                $accepted = stream_socket_accept($server, 5);
                $ok = $accepted !== false && str_contains((string) fread($accepted, 65536), '{"tenantId":1}');
                if ($accepted !== false) {
                    fwrite($accepted, self::response(1, []));
                }
                posix_kill(posix_getpid(), $ok ? SIGTERM : SIGKILL);
            }
            $bus->publish('{"tenantId":1}');
            pcntl_waitpid($pid, $status);
            self::assertSame(SIGTERM, pcntl_wtermsig($status), $case);
            if ($case === 'idle') {
                self::assertSame('', stream_get_contents($staleServer), '旧连接没有收到消息');
                fclose($staleServer);
            }
            fclose($server);
        }
    }

    /** @param array<string, string> $fields */
    private static function response(int $opaque, array $fields, string $body = ''): string
    {
        $header = json_encode(['opaque' => $opaque, 'code' => 0, 'extFields' => $fields], JSON_THROW_ON_ERROR);

        return pack('NN', 4 + strlen($header . $body), strlen($header)) . $header . $body;
    }

    private static function record(string $body, bool $compressed = false): string
    {
        // 第三个样本含 IPv6 生产者和存储地址、zlib 压缩。
        $size = $compressed ? 112 : 88;
        if ($compressed) {
            $body = gzcompress($body);
            self::assertIsString($body);
        }

        return pack('Nx32N', $size + strlen($body), $compressed ? 49 : 0)
            . str_repeat("\0", $size - 44) . pack('N', strlen($body)) . $body;
    }
}
