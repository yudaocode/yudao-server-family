<?php

declare(strict_types=1);

namespace app\framework\websocket\workerman;

use app\framework\web\json\Json;

/**
 * 网关直接写出的 HTTP/1.1 响应。普通响应都带 Content-Length 并关闭连接；SSE 响应用分块传输。
 */
final class RawHttp
{
    private const array REASONS = [
        101 => 'Switching Protocols',
        200 => 'OK',
        400 => 'Bad Request',
        404 => 'Not Found',
        405 => 'Method Not Allowed',
        426 => 'Upgrade Required',
        431 => 'Request Header Fields Too Large',
        500 => 'Internal Server Error',
        503 => 'Service Unavailable',
    ];

    /**
     * @param array<string, string> $headers
     */
    public static function response(int $status, array $headers, string $body): string
    {
        $headers['Content-Length'] = (string) strlen($body);
        $headers['Connection'] = 'close';

        return self::head($status, $headers) . $body;
    }

    /**
     * 统一 JSON 响应（HTTP 200，code、data、msg）。
     */
    public static function json(int $code, mixed $data, string $msg): string
    {
        return self::response(200, ['Content-Type' => 'application/json'], Json::encode(['code' => $code, 'data' => $data, 'msg' => $msg]));
    }

    /**
     * @param array<string, string> $headers
     */
    public static function head(int $status, array $headers): string
    {
        $head = 'HTTP/1.1 ' . $status . ' ' . (self::REASONS[$status] ?? 'Unknown') . "\r\n";
        foreach ($headers as $name => $value) {
            $head .= $name . ': ' . $value . "\r\n";
        }

        return $head . "\r\n";
    }

    /**
     * 分块传输的一块；空串会被当成结束块，所以调用方不传空串。
     */
    public static function chunk(string $data): string
    {
        return dechex(strlen($data)) . "\r\n" . $data . "\r\n";
    }

    public static function lastChunk(): string
    {
        return "0\r\n\r\n";
    }
}
