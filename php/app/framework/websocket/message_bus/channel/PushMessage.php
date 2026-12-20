<?php

declare(strict_types=1);

namespace app\framework\websocket\message_bus\channel;

/**
 * 经 Channel 从 FPM（或执行进程）发给网关的一条推送，对应 Java AbstractWebSocketMessageSender、SseMessageSender
 * 发布时附带的字段：投递方式、消息租户、接收的用户类型与用户编号、消息类型、内容（JSON 文本）、eventId、timestamp。
 *
 * 投递规则同 Java：tenantId 为 null 不按租户过滤；userId 为 null 发给该用户类型的全部连接。
 * Channel 上传的是 JSON 文本，网关只接受字段齐全、类型正确的消息。
 */
final readonly class PushMessage
{
    /** Channel 的频道名。 */
    public const string CHANNEL = 'yudao.push';

    public const string TRANSPORT_WEBSOCKET = 'websocket';
    public const string TRANSPORT_SSE = 'sse';

    public function __construct(
        public string $transport,
        public ?int $tenantId,
        public int $userType,
        public ?int $userId,
        public string $type,
        public string $content,
        public string $eventId,
        public int $timestamp,
    ) {}

    /**
     * 新建一条消息：eventId 是随机 UUID v4 去掉横线（Java IdUtil.fastSimpleUUID），timestamp 是当前毫秒。
     */
    public static function create(string $transport, ?int $tenantId, int $userType, ?int $userId, string $type, string $content): self
    {
        return new self($transport, $tenantId, $userType, $userId, $type, $content, self::newId(), (int) floor(microtime(true) * 1000));
    }

    /**
     * 32 位小写十六进制的随机 UUID v4（去掉横线）。
     */
    public static function newId(): string
    {
        $bytes = random_bytes(16);
        $bytes[6] = chr((ord($bytes[6]) & 0x0F) | 0x40);
        $bytes[8] = chr((ord($bytes[8]) & 0x3F) | 0x80);

        return bin2hex($bytes);
    }

    public function toJson(): string
    {
        return json_encode([
            'transport' => $this->transport,
            'tenantId' => $this->tenantId,
            'userType' => $this->userType,
            'userId' => $this->userId,
            'type' => $this->type,
            'content' => $this->content,
            'eventId' => $this->eventId,
            'timestamp' => $this->timestamp,
        ], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
    }

    /**
     * 解析 Channel 收到的消息；格式不对返回 null（由网关记日志后丢弃）。
     */
    public static function fromJson(mixed $json): ?self
    {
        if (!is_string($json)) {
            return null;
        }
        try {
            $data = json_decode($json, true, 4, JSON_THROW_ON_ERROR);
        } catch (\JsonException) {
            return null;
        }
        if (!is_array($data)) {
            return null;
        }
        $transport = $data['transport'] ?? null;
        $tenantId = $data['tenantId'] ?? null;
        $userType = $data['userType'] ?? null;
        $userId = $data['userId'] ?? null;
        $type = $data['type'] ?? null;
        $content = $data['content'] ?? null;
        $eventId = $data['eventId'] ?? null;
        $timestamp = $data['timestamp'] ?? null;
        if (!in_array($transport, [self::TRANSPORT_WEBSOCKET, self::TRANSPORT_SSE], true)
            || ($tenantId !== null && !is_int($tenantId)) || !is_int($userType) || ($userId !== null && !is_int($userId))
            || !is_string($type) || $type === '' || !is_string($content) || !is_string($eventId) || !is_int($timestamp)) {
            return null;
        }

        return new self($transport, $tenantId, $userType, $userId, $type, $content, $eventId, $timestamp);
    }
}
