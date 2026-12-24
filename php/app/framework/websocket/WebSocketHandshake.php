<?php

declare(strict_types=1);

namespace app\framework\websocket;

/**
 * WebSocket 握手的校验，顺序同 Spring 6.2 AbstractHandshakeHandler#doHandshake（拦截器之后）：
 * 方法不是 GET 405（Allow: GET,CONNECT）→ Upgrade 不是 websocket 400 → Connection 不含 upgrade 400 →
 * 缺 Sec-WebSocket-Key 400 → 版本不是 13 426（Sec-WebSocket-Version: 13）。允许的来源与 Java 一样不限制。
 */
final class WebSocketHandshake
{
    private const string GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

    /**
     * 不能升级时返回 [状态码, 响应头, 响应体]（都没有 Content-Type），可以升级时返回 null。
     *
     * @param string $connection Connection 请求头的全部取值（逗号连接）
     * @return array{int, array<string, string>, string}|null
     */
    public static function reject(string $method, string $upgrade, string $connection, string $version, string $key): ?array
    {
        if ($method !== 'GET') {
            return [405, ['Allow' => 'GET,CONNECT'], ''];
        }
        if (strcasecmp(trim($upgrade), 'websocket') !== 0) {
            return [400, [], 'Can "Upgrade" only to "WebSocket".'];
        }
        $tokens = array_map(static fn(string $token): string => strtolower(trim($token)), explode(',', $connection));
        if (!in_array('upgrade', $tokens, true)) {
            return [400, [], '"Connection" must be "upgrade".'];
        }
        if (trim($key) === '') {
            return [400, [], ''];
        }
        if (trim($version) !== '13') {
            return [426, ['Sec-WebSocket-Version' => '13'], ''];
        }

        return null;
    }

    public static function accept(string $key): string
    {
        return base64_encode(sha1(trim($key) . self::GUID, true));
    }
}
