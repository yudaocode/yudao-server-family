<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 渠道请求用 curl 发送（同 Go `NewHTTPClient`）：连接 10 秒、整体 30 秒超时（Hutool 默认不限时），不跟随重定向（签名过的
 * 请求不应转发到别的地址），只允许 HTTP、HTTPS，响应体上限 8 MiB。失败只返回固定的阶段文案，不带请求地址与底层错误。
 */
final class CurlSmsHttp implements SmsHttp
{
    public const int MAX_RESPONSE_BYTES = 8 << 20;

    /**
     * libcurl 的错误码（PHP 没有为每个都定义常量）：28 CURLE_OPERATION_TIMEDOUT。
     */
    private const int OPERATION_TIMEDOUT = 28;

    /**
     * 连接阶段：5 COULDNT_RESOLVE_PROXY、6 COULDNT_RESOLVE_HOST、7 COULDNT_CONNECT、35 SSL_CONNECT_ERROR、58 SSL_CERTPROBLEM、
     * 59 SSL_CIPHER、60 PEER_FAILED_VERIFICATION、77 SSL_CACERT_BADFILE。
     */
    private const array CONNECT_ERRORS = [5, 6, 7, 35, 58, 59, 60, 77];

    /**
     * 读取响应：18 PARTIAL_FILE、23 WRITE_ERROR、56 RECV_ERROR。
     */
    private const array READ_ERRORS = [18, 23, 56];

    public function __construct(
        private readonly int $connectTimeoutSeconds = 10,
        private readonly int $timeoutSeconds = 30,
    ) {}

    public function request(string $method, string $url, string $host, array $headers, ?string $body): string
    {
        if ($url === '' || $method === '') {
            throw new ChannelException(ChannelException::REQUEST);
        }
        $handle = curl_init();
        $lines = ['Expect:'];
        foreach ($headers as [$name, $value]) {
            // Host 由 URL 决定（JDK 的 HttpURLConnection 同样忽略显式设置的 Host 头）
            if (strcasecmp($name, 'host') !== 0) {
                $lines[] = $name . ': ' . $value;
            }
        }
        $data = '';
        $oversize = false;
        $options = [
            CURLOPT_URL => $url,
            CURLOPT_CUSTOMREQUEST => $method,
            CURLOPT_HTTPHEADER => $lines,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_CONNECTTIMEOUT => $this->connectTimeoutSeconds,
            CURLOPT_TIMEOUT => $this->timeoutSeconds,
            CURLOPT_PROTOCOLS => CURLPROTO_HTTP | CURLPROTO_HTTPS,
            CURLOPT_HEADER => false,
            CURLOPT_WRITEFUNCTION => static function ($curl, string $chunk) use (&$data, &$oversize): int {
                if (strlen($data) + strlen($chunk) > self::MAX_RESPONSE_BYTES) {
                    $oversize = true;

                    return 0;
                }
                $data .= $chunk;

                return strlen($chunk);
            },
        ];
        if ($body !== null) {
            $options[CURLOPT_POSTFIELDS] = $body;
        }
        curl_setopt_array($handle, $options);
        $ok = curl_exec($handle);
        $errno = curl_errno($handle);
        curl_close($handle);
        if ($oversize) {
            throw new ChannelException(ChannelException::READ);
        }
        if ($ok === false || $errno !== 0) {
            throw match (true) {
                $errno === self::OPERATION_TIMEDOUT => new ChannelException(ChannelException::TIMEOUT, true),
                in_array($errno, self::CONNECT_ERRORS, true) => new ChannelException(ChannelException::CONNECT),
                in_array($errno, self::READ_ERRORS, true) => new ChannelException(ChannelException::READ),
                default => new ChannelException(ChannelException::REQUEST),
            };
        }

        return $data;
    }
}
