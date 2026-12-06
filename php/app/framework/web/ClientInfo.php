<?php

declare(strict_types=1);

namespace app\framework\web;

/**
 * 请求方信息：Hutool ServletUtil#getClientIP 与 User-Agent。
 */
final class ClientInfo
{
    private const array IP_HEADERS = [
        'X-Forwarded-For', 'X-Real-IP', 'Proxy-Client-IP', 'WL-Proxy-Client-IP', 'HTTP_CLIENT_IP', 'HTTP_X_FORWARDED_FOR',
    ];

    /**
     * 依次读代理头，取第一个非 unknown 的地址，最后用连接地址。
     */
    public static function ip(HttpRequest $request): string
    {
        foreach (self::IP_HEADERS as $header) {
            $value = $request->headerValue($header);
            if ($value === '') {
                continue;
            }
            foreach (explode(',', $value) as $part) {
                $part = trim($part);
                if ($part !== '' && strcasecmp($part, 'unknown') !== 0) {
                    return $part;
                }
            }
        }

        return (string) $request->server('REMOTE_ADDR');
    }

    public static function userAgent(HttpRequest $request): string
    {
        return $request->headerValue('user-agent');
    }
}
