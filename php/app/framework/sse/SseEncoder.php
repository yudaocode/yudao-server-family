<?php

declare(strict_types=1);

namespace app\framework\sse;

use app\framework\sse\enums\SseCloseReason;
use app\framework\web\json\Json;

/**
 * SSE 事件的文本格式（Java SseEventEncoder 与 Spring SseEventBuilderImpl）：
 *
 * - 首帧：`retry:5000`、`event:connected`、data {connectionId, heartbeatInterval, retryInterval, serverTime}；
 * - 业务：`event:{type}`（空时 message）、`id:{eventId}`、data {type, content, eventId, timestamp}；
 * - 关闭：`event:close`、data {reason, reconnect, message}；
 * - 心跳注释：`:ping {毫秒}`。
 *
 * event、id 去掉 CR、LF；data 含换行时拆成多行 `data:`；每个事件以空行结束。
 */
final class SseEncoder
{
    public const int RETRY_MILLIS = 5000;

    public static function connected(string $connectionId, int $heartbeatMillis, int $serverTime): string
    {
        return 'retry:' . self::RETRY_MILLIS . "\nevent:connected\n" . self::data(Json::encode([
            'connectionId' => $connectionId,
            'heartbeatInterval' => $heartbeatMillis,
            'retryInterval' => self::RETRY_MILLIS,
            'serverTime' => $serverTime,
        ])) . "\n";
    }

    public static function message(string $type, string $content, string $eventId, int $timestamp): string
    {
        $event = self::singleLine($type);

        return 'event:' . ($event === '' ? 'message' : $event) . "\nid:" . self::singleLine($eventId) . "\n"
            . self::data(Json::encode([
                'type' => $type,
                'content' => $content,
                'eventId' => $eventId,
                'timestamp' => $timestamp,
            ])) . "\n";
    }

    public static function close(SseCloseReason $reason): string
    {
        return "event:close\n" . self::data(Json::encode([
            'reason' => $reason->value,
            'reconnect' => $reason->reconnect(),
            'message' => $reason->message(),
        ])) . "\n";
    }

    public static function heartbeat(int $millis): string
    {
        return ':ping ' . $millis . "\n\n";
    }

    private static function data(string $text): string
    {
        $result = '';
        foreach (preg_split('/\r\n|\r|\n/', $text) ?: [$text] as $line) {
            $result .= 'data:' . $line . "\n";
        }

        return $result;
    }

    private static function singleLine(string $value): string
    {
        return str_replace(["\r", "\n"], '', $value);
    }
}
