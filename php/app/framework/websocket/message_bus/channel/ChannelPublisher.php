<?php

declare(strict_types=1);

namespace app\framework\websocket\message_bus\channel;

use app\framework\config\YudaoConfig;
use Psr\Log\LoggerInterface;

/**
 * FPM（或执行进程）向网关发布推送：每次发布新建一条到 Channel 服务的 TCP 连接，按 Channel 的 frame 协议写一条
 * publish 后关闭，不在静态属性里保留连接。
 *
 * 尽力交付（php/AGENTS.md 第 7 节）：连接或写入失败只记日志、返回 false，调用方照常返回；写入成功只说明交给了内核
 * 发送缓冲，没有送达确认。只发标量组成的数组，Channel 服务端用 unserialize 解析，所以 Channel 端口只能在内部网络监听。
 */
final class ChannelPublisher
{
    private const float CONNECT_TIMEOUT_SECONDS = 1.0;

    public function __construct(
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
    ) {}

    public function publish(PushMessage $message, string $channel = PushMessage::CHANNEL): bool
    {
        $body = serialize(['type' => 'publish', 'channels' => [$channel], 'data' => $message->toJson()]);
        $frame = pack('N', 4 + strlen($body)) . $body;
        $errno = 0;
        $error = '';
        set_error_handler(static fn(): bool => true);
        try {
            $socket = stream_socket_client(
                'tcp://' . $this->config->channelHost . ':' . $this->config->channelPort,
                $errno,
                $error,
                self::CONNECT_TIMEOUT_SECONDS,
            );
            if ($socket === false) {
                $this->logger->warning('推送发布失败：连接 Channel 失败', ['type' => $message->type, 'errno' => $errno]);

                return false;
            }
            try {
                stream_set_timeout($socket, 1);
                $written = 0;
                $total = strlen($frame);
                while ($written < $total) {
                    $count = fwrite($socket, substr($frame, $written));
                    if ($count === false || $count === 0) {
                        $this->logger->warning('推送发布失败：写入 Channel 失败', ['type' => $message->type]);

                        return false;
                    }
                    $written += $count;
                }

                return true;
            } finally {
                fclose($socket);
            }
        } finally {
            restore_error_handler();
        }
    }
}
