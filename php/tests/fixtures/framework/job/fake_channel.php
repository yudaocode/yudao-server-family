<?php

declare(strict_types=1);

/*
 * JobControlClientTest 用的最小 Channel 服务端：只绑 127.0.0.1 随机端口，按 Workerman Channel 的帧协议（4 字节大端长度含头 + serialize）
 * 处理 subscribe、publish，把收到的控制请求写进日志文件，并按场景扮演调度进程回执。
 *
 * 用法：php fake_channel.php <配置 JSON 文件>。配置：portFile、logFile、mode：
 * - ack：回 ok；reject：回 ok=false 与 message；silent：不回；close：收到请求后关闭连接；foreign：先回一条别的请求的回执再回自己的；
 * - slow：等 delayMs 毫秒再回 ok。
 */

$config = json_decode((string) file_get_contents($argv[1]), true, 512, JSON_THROW_ON_ERROR);
$server = stream_socket_server('tcp://127.0.0.1:0', $errno, $error);
if ($server === false) {
    fwrite(STDERR, $error . "\n");
    exit(1);
}
$name = (string) stream_socket_get_name($server, false);
file_put_contents($config['portFile'] . '.tmp', substr($name, (int) strrpos($name, ':') + 1));
rename($config['portFile'] . '.tmp', $config['portFile']);

$requests = [];
$logRequest = static function (array $request) use (&$requests, $config): void {
    $requests[] = $request;
    file_put_contents($config['logFile'] . '.tmp', json_encode($requests, JSON_THROW_ON_ERROR));
    rename($config['logFile'] . '.tmp', $config['logFile']);
};

/** @var array<int, resource> $clients */
$clients = [];
/** @var array<int, string> $buffers */
$buffers = [];
/** @var array<int, list<string>> $subscribed */
$subscribed = [];

$send = static function ($conn, string $channel, string $data): void {
    $body = serialize(['type' => 'event', 'channel' => $channel, 'data' => $data]);
    @fwrite($conn, pack('N', 4 + strlen($body)) . $body);
};

while (is_resource($server)) {
    $read = array_merge([$server], $clients);
    $write = null;
    $except = null;
    if (@stream_select($read, $write, $except, 1) === false) {
        continue;
    }
    foreach ($read as $stream) {
        if ($stream === $server) {
            $conn = @stream_socket_accept($server, 0);
            if ($conn !== false) {
                $clients[(int) $conn] = $conn;
                $buffers[(int) $conn] = '';
                $subscribed[(int) $conn] = [];
            }
            continue;
        }
        $key = (int) $stream;
        $chunk = @fread($stream, 65536);
        if ($chunk === false || $chunk === '') {
            fclose($stream);
            unset($clients[$key], $buffers[$key], $subscribed[$key]);
            continue;
        }
        $buffers[$key] .= $chunk;
        while (strlen($buffers[$key]) >= 4) {
            $unpacked = unpack('N', $buffers[$key]);
            $length = is_array($unpacked) ? (int) $unpacked[1] : 0;
            if ($length < 4) {
                $buffers[$key] = '';
                break;
            }
            if (strlen($buffers[$key]) < $length) {
                break;
            }
            $message = unserialize(substr($buffers[$key], 4, $length - 4), ['allowed_classes' => false]);
            $buffers[$key] = substr($buffers[$key], $length);
            if (!is_array($message)) {
                continue;
            }
            if ($message['type'] === 'subscribe') {
                $subscribed[$key] = array_merge($subscribed[$key], $message['channels']);
            } elseif ($message['type'] === 'publish' && in_array('yudao:job:control', $message['channels'], true)) {
                $request = json_decode($message['data'], true, 8, JSON_THROW_ON_ERROR);
                $logRequest($request);
                $ackChannel = 'yudao:job:ack:' . $request['requestId'];
                $reply = static fn(string $id, bool $ok, string $text): string => json_encode(['requestId' => $id, 'ok' => $ok, 'message' => $text], JSON_THROW_ON_ERROR);
                switch ($config['mode']) {
                    case 'silent':
                        break;
                    case 'close':
                        fclose($stream);
                        unset($clients[$key], $buffers[$key], $subscribed[$key]);
                        continue 3;
                    case 'reject':
                        $send($stream, $ackChannel, $reply($request['requestId'], false, '定时任务调度进程正在停止'));
                        break;
                    case 'foreign':
                        $send($stream, $ackChannel, $reply(str_repeat('f', 32), true, ''));
                        $send($stream, 'yudao:job:ack:other', $reply($request['requestId'], true, ''));
                        $send($stream, $ackChannel, $reply($request['requestId'], true, ''));
                        break;
                    case 'slow':
                        usleep(((int) $config['delayMs']) * 1000);
                        $send($stream, $ackChannel, $reply($request['requestId'], true, ''));
                        break;
                    default:
                        if (in_array($ackChannel, $subscribed[$key], true)) {
                            $send($stream, $ackChannel, $reply($request['requestId'], true, ''));
                        }
                }
            }
        }
    }
}
