<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\config\YudaoConfig;
use app\framework\exception\ServiceException;
use Psr\Log\LoggerInterface;

/**
 * FPM 向调度进程发控制命令（手动触发、同步）并等回执。
 *
 * 每次命令新建一条到 Channel 服务的 TCP 连接（不在静态属性里保留连接）：订阅这次请求专属的回执频道、再向控制频道发布请求，
 * 在期限内等调度进程的回执（JobControlMessage）。收到成功回执才返回；Channel 连不上、期限内没有回执（调度进程没起、
 * 卡住）、回执表示失败都抛系统异常（code 500，文案受控，不带内部细节），不伪造成功。命令没有持久化：超时的命令调度进程
 * 之后可能仍收到并执行，调用方按失败告知用户，由用户决定重试。
 */
final class JobControlClient
{
    /** 等回执的总期限（秒）。 */
    public const float ACK_TIMEOUT_SECONDS = 3.0;

    private const float CONNECT_TIMEOUT_SECONDS = 1.0;

    private const int MAX_FRAME_BYTES = 1_048_576;

    public function __construct(
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
        private readonly float $timeoutSeconds = self::ACK_TIMEOUT_SECONDS,
    ) {}

    /**
     * 「执行一次」：调度进程把它排进队列（处理器空闲时开始）之后回执，不等执行结果。
     *
     * @throws ServiceException 没有成功回执
     */
    public function trigger(int $jobId, string $handlerName, ?string $handlerParam): void
    {
        $requestId = bin2hex(random_bytes(16));
        $this->request($requestId, JobControlMessage::trigger($requestId, $jobId, $handlerName, $handlerParam), 'trigger');
    }

    /**
     * 「同步」：调度进程按库重建调度之后回执。
     *
     * @throws ServiceException 没有成功回执
     */
    public function sync(): void
    {
        $requestId = bin2hex(random_bytes(16));
        $this->request($requestId, JobControlMessage::sync($requestId), 'sync');
    }

    private function request(string $requestId, string $json, string $type): void
    {
        $deadline = microtime(true) + $this->timeoutSeconds;
        $errno = 0;
        $error = '';
        set_error_handler(static fn(): bool => true);
        try {
            $socket = stream_socket_client(
                'tcp://' . $this->config->channelHost . ':' . $this->config->channelPort,
                $errno,
                $error,
                min(self::CONNECT_TIMEOUT_SECONDS, $this->timeoutSeconds),
            );
            if ($socket === false) {
                $this->logger->warning('定时任务控制命令失败：连接 Channel 失败', ['type' => $type, 'errno' => $errno]);

                throw self::unavailable();
            }
            try {
                $this->write($socket, ['type' => 'subscribe', 'channels' => [JobControlMessage::ackChannel($requestId)]], $deadline, $type);
                $this->write($socket, ['type' => 'publish', 'channels' => [JobControlMessage::CONTROL_CHANNEL], 'data' => $json], $deadline, $type);
                $reply = $this->awaitReply($socket, $requestId, $deadline, $type);
            } finally {
                fclose($socket);
            }
        } finally {
            restore_error_handler();
        }
        if (!$reply['ok']) {
            $this->logger->warning('定时任务控制命令被调度进程拒绝', ['type' => $type, 'message' => $reply['message']]);

            throw ServiceException::raw(500, $reply['message'] === '' ? '定时任务调度进程拒绝了命令' : $reply['message']);
        }
    }

    /**
     * @param resource $socket
     * @param array<string, mixed> $message
     */
    private function write($socket, array $message, float $deadline, string $type): void
    {
        $body = serialize($message);
        $frame = pack('N', 4 + strlen($body)) . $body;
        $written = 0;
        $total = strlen($frame);
        while ($written < $total) {
            $remaining = $deadline - microtime(true);
            if ($remaining <= 0) {
                $this->logger->warning('定时任务控制命令失败：写入 Channel 超时', ['type' => $type]);

                throw self::noAck();
            }
            stream_set_timeout($socket, max(1, (int) ceil($remaining)));
            $count = fwrite($socket, substr($frame, $written));
            if ($count === false || $count === 0) {
                $this->logger->warning('定时任务控制命令失败：写入 Channel 失败', ['type' => $type]);

                throw self::unavailable();
            }
            $written += $count;
        }
    }

    /**
     * @param resource $socket
     * @return array{ok: bool, message: string}
     */
    private function awaitReply($socket, string $requestId, float $deadline, string $type): array
    {
        $ackChannel = JobControlMessage::ackChannel($requestId);
        $buffer = '';
        while (true) {
            $remaining = $deadline - microtime(true);
            if ($remaining <= 0) {
                $this->logger->warning('定时任务控制命令没有收到调度进程的回执', ['type' => $type]);

                throw self::noAck();
            }
            $read = [$socket];
            $write = null;
            $except = null;
            $seconds = (int) floor($remaining);
            $ready = stream_select($read, $write, $except, $seconds, (int) (($remaining - $seconds) * 1_000_000));
            if ($ready === false) {
                $this->logger->warning('定时任务控制命令失败：等待 Channel 回执出错', ['type' => $type]);

                throw self::unavailable();
            }
            if ($ready === 0) {
                continue;
            }
            $chunk = fread($socket, 65536);
            if ($chunk === false || $chunk === '') {
                $this->logger->warning('定时任务控制命令失败：Channel 连接已关闭', ['type' => $type]);

                throw self::unavailable();
            }
            $buffer .= $chunk;
            while (strlen($buffer) >= 4) {
                $unpacked = unpack('N', $buffer);
                $length = is_array($unpacked) ? (int) $unpacked[1] : 0;
                if ($length < 4 || $length > self::MAX_FRAME_BYTES) {
                    $this->logger->warning('定时任务控制命令失败：Channel 帧长度不合法', ['type' => $type]);

                    throw self::unavailable();
                }
                if (strlen($buffer) < $length) {
                    break;
                }
                $body = substr($buffer, 4, $length - 4);
                $buffer = substr($buffer, $length);
                $event = unserialize($body, ['allowed_classes' => false]);
                if (!is_array($event) || ($event['type'] ?? null) !== 'event' || ($event['channel'] ?? null) !== $ackChannel) {
                    continue;
                }
                $reply = JobControlMessage::parseReply($event['data'] ?? null, $requestId);
                if ($reply !== null) {
                    return $reply;
                }
            }
        }
    }

    private static function unavailable(): ServiceException
    {
        return ServiceException::raw(500, '定时任务调度进程不可用，请稍后重试');
    }

    private static function noAck(): ServiceException
    {
        return ServiceException::raw(500, '定时任务调度进程没有确认命令，请确认调度进程已启动后重试');
    }
}
