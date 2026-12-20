<?php

declare(strict_types=1);

namespace app\framework\job;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use Psr\Log\LoggerInterface;

/**
 * FPM 向调度进程发控制命令（手动触发、同步）并等回执。
 *
 * 每次命令新建一条到 Channel 服务的 TCP 连接（不在静态属性里保留连接）：订阅这次请求专属的回执频道、再向控制频道发布请求，
 * 在期限内等调度进程的回执（JobControlMessage）。收到成功回执才返回，其余都抛系统异常（code 500，文案受控，不带内部细节），
 * 不伪造成功。失败按命令是否已经发出分成两种，文案不同：
 *
 * - 没有发出（Channel 连不上，或发布请求的帧没有完整写出）：调度进程收不到，可以直接重试。
 * - 已经发出、结果未知（期限内没有回执、等回执时连接断开或出错）：调度进程收到命令后先排队（手动触发）或重建调度（同步）、
 *   再回执，回执丢失或迟到时命令可能已经生效；调度进程没起或卡住时同样收不到回执，FPM 分不清这两种。命令不持久化、没有去重，
 *   手动触发直接重试可能再执行一次，所以文案只说结果未知、请先看执行日志，不说失败。同步会按数据库、以当时的时刻重建
 *   各任务的下一次触发（JobReconciler::sync 替换原有的调度槽），重新同步同样如此；文案只说明这一点，不承诺没有影响。
 * - 调度进程明确拒绝（回执 ok=false，如正在停止）：没有生效。
 */
final class JobControlClient
{
    /** 等回执的总期限（秒）。 */
    public const float ACK_TIMEOUT_SECONDS = 3.0;

    public const string NOT_SENT_MESSAGE = '定时任务调度通道不可用，命令没有发出，请稍后重试';

    public const string TRIGGER_UNKNOWN_MESSAGE = '「执行一次」已发给调度进程，但没有收到确认，结果未知：任务可能已排队执行。请先查看调度日志，确认没有执行再重试，避免重复执行';

    public const string SYNC_UNKNOWN_MESSAGE = '「同步」已发给调度进程，但没有收到确认，结果未知。请确认调度进程正在运行后再同步（同步会按数据库重建各任务的调度）';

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
                $this->logger->warning('定时任务控制命令没有发出：连接 Channel 失败', ['type' => $type, 'errno' => $errno]);

                throw self::notSent();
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
     * 写出一帧；没有完整写出时 Channel 服务端丢弃这条连接上的残帧，所以按没有发出处理。
     *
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
                $this->logger->warning('定时任务控制命令没有发出：写入 Channel 超时', ['type' => $type]);

                throw self::notSent();
            }
            $seconds = (int) floor($remaining);
            stream_set_timeout($socket, $seconds, (int) (($remaining - $seconds) * 1_000_000));
            $count = fwrite($socket, substr($frame, $written));
            if ($count === false || $count === 0) {
                $this->logger->warning('定时任务控制命令没有发出：写入 Channel 失败', ['type' => $type]);

                throw self::notSent();
            }
            $written += $count;
        }
    }

    /**
     * 请求已经发出之后等回执；拿不到时结果未知。
     *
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
                $this->logger->warning('定时任务控制命令已发出，没有收到调度进程的回执，结果未知', ['type' => $type]);

                throw self::unknown($type);
            }
            $read = [$socket];
            $write = null;
            $except = null;
            $seconds = (int) floor($remaining);
            $ready = stream_select($read, $write, $except, $seconds, (int) (($remaining - $seconds) * 1_000_000));
            if ($ready === false) {
                $this->logger->warning('定时任务控制命令已发出，结果未知：等待 Channel 回执出错', ['type' => $type]);

                throw self::unknown($type);
            }
            if ($ready === 0) {
                continue;
            }
            $chunk = fread($socket, 65536);
            if ($chunk === false || $chunk === '') {
                $this->logger->warning('定时任务控制命令已发出，结果未知：Channel 连接已关闭', ['type' => $type]);

                throw self::unknown($type);
            }
            $buffer .= $chunk;
            while (strlen($buffer) >= 4) {
                $unpacked = unpack('N', $buffer);
                $length = is_array($unpacked) ? (int) $unpacked[1] : 0;
                if ($length < 4 || $length > self::MAX_FRAME_BYTES) {
                    $this->logger->warning('定时任务控制命令已发出，结果未知：Channel 帧长度不合法', ['type' => $type]);

                    throw self::unknown($type);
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

    private static function notSent(): ServiceException
    {
        return ServiceException::raw(500, self::NOT_SENT_MESSAGE);
    }

    private static function unknown(string $type): ServiceException
    {
        return ServiceException::raw(500, $type === 'trigger' ? self::TRIGGER_UNKNOWN_MESSAGE : self::SYNC_UNKNOWN_MESSAGE);
    }
}
