<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * FPM 与调度进程之间的控制消息（经 Workerman Channel，php/AGENTS.md 第 3 节）。
 *
 * 请求发到 CONTROL_CHANNEL，`data` 是 JSON 字符串：`{"requestId":…,"type":"trigger"|"sync",…}`，trigger 另带 `jobId`、
 * `handlerName`、`handlerParam`。调度进程接受命令（手动触发已排队，或同步已对齐）之后，把回执发到该请求专属的
 * ackChannel：`{"requestId":…,"ok":true|false,"message":…}`。FPM 先订阅回执频道再发布请求，所以回执不会赶在订阅之前。
 * Channel 本身没有送达确认，回执就是应用层的确认；没有回执（调度进程没起、Channel 不通）一律按失败处理，不伪造成功。
 */
final class JobControlMessage
{
    public const string CONTROL_CHANNEL = 'yudao:job:control';

    private const string ACK_CHANNEL_PREFIX = 'yudao:job:ack:';

    public const string TYPE_TRIGGER = 'trigger';

    public const string TYPE_SYNC = 'sync';

    public static function ackChannel(string $requestId): string
    {
        return self::ACK_CHANNEL_PREFIX . $requestId;
    }

    public static function isRequestId(string $requestId): bool
    {
        return preg_match('/^[0-9a-f]{32}\z/', $requestId) === 1;
    }

    public static function trigger(string $requestId, int $jobId, string $handlerName, ?string $handlerParam): string
    {
        return json_encode([
            'requestId' => $requestId,
            'type' => self::TYPE_TRIGGER,
            'jobId' => $jobId,
            'handlerName' => $handlerName,
            'handlerParam' => $handlerParam,
        ], JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    }

    public static function sync(string $requestId): string
    {
        return json_encode(['requestId' => $requestId, 'type' => self::TYPE_SYNC], JSON_THROW_ON_ERROR);
    }

    public static function reply(string $requestId, bool $ok, string $message): string
    {
        return json_encode(['requestId' => $requestId, 'ok' => $ok, 'message' => $message], JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE);
    }

    /**
     * 解析请求；不合法（不是 JSON、缺字段、类型不对、请求编号不是 32 位十六进制）时返回 null，调度进程丢弃不回。
     *
     * @return array{requestId: string, type: string, jobId: int, handlerName: string, handlerParam: ?string}|null
     */
    public static function parseRequest(mixed $data): ?array
    {
        $decoded = self::decode($data);
        if ($decoded === null || !isset($decoded['requestId'], $decoded['type'])
            || !is_string($decoded['requestId']) || !self::isRequestId($decoded['requestId'])) {
            return null;
        }
        if ($decoded['type'] === self::TYPE_SYNC) {
            return ['requestId' => $decoded['requestId'], 'type' => self::TYPE_SYNC, 'jobId' => 0, 'handlerName' => '', 'handlerParam' => null];
        }
        if ($decoded['type'] !== self::TYPE_TRIGGER
            || !isset($decoded['jobId'], $decoded['handlerName']) || !is_int($decoded['jobId']) || !is_string($decoded['handlerName'])
            || !array_key_exists('handlerParam', $decoded) || !($decoded['handlerParam'] === null || is_string($decoded['handlerParam']))) {
            return null;
        }

        return [
            'requestId' => $decoded['requestId'],
            'type' => self::TYPE_TRIGGER,
            'jobId' => $decoded['jobId'],
            'handlerName' => $decoded['handlerName'],
            'handlerParam' => $decoded['handlerParam'],
        ];
    }

    /**
     * 解析回执；requestId 与期望的不一致、字段不对时返回 null。
     *
     * @return array{ok: bool, message: string}|null
     */
    public static function parseReply(mixed $data, string $expectedRequestId): ?array
    {
        $decoded = self::decode($data);
        if ($decoded === null || ($decoded['requestId'] ?? null) !== $expectedRequestId
            || !isset($decoded['ok'], $decoded['message']) || !is_bool($decoded['ok']) || !is_string($decoded['message'])) {
            return null;
        }

        return ['ok' => $decoded['ok'], 'message' => $decoded['message']];
    }

    /**
     * @return array<mixed>|null
     */
    private static function decode(mixed $data): ?array
    {
        if (!is_string($data)) {
            return null;
        }
        try {
            $decoded = json_decode($data, true, 8, JSON_THROW_ON_ERROR);
        } catch (\JsonException) {
            return null;
        }

        return is_array($decoded) ? $decoded : null;
    }
}
