<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台请求用 curl 发送（同 Go `NewHTTPClient`）：连接 10 秒、整体 30 秒超时，不跟随重定向，只允许 HTTP、HTTPS，
 * 不读 HTTP(S)_PROXY 等环境变量（请求里的密钥与授权码不经过代理），响应体上限 8 MiB。
 */
final class CurlSocialHttp implements SocialHttp
{
    public const int MAX_RESPONSE_BYTES = 8 << 20;

    /** libcurl 错误码到固定分类（PHP 没有为每个都定义常量）。 */
    private const array CATEGORIES = [
        5 => '代理解析失败',
        6 => '域名解析失败',
        7 => '连接被拒绝',
        28 => '超时',
        35 => 'TLS 握手失败',
        51 => '证书校验失败',
        52 => '连接被关闭',
        56 => '连接被关闭',
        58 => '证书校验失败',
        60 => '证书校验失败',
        77 => '证书校验失败',
    ];

    public function __construct(
        private readonly int $connectTimeoutSeconds = 10,
        private readonly int $timeoutSeconds = 30,
    ) {}

    public function request(string $method, string $url, string $host, array $headers, ?string $body): array
    {
        if ($url === '' || $method === '') {
            throw new SocialHttpException('请求失败');
        }
        $handle = curl_init();
        $lines = ['Expect:', 'Host: ' . $host];
        foreach ($headers as [$name, $value]) {
            $lines[] = $name . ': ' . $value;
        }
        $data = '';
        $oversize = false;
        $options = [
            CURLOPT_URL => $url,
            CURLOPT_CUSTOMREQUEST => $method,
            CURLOPT_HTTPHEADER => $lines,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_PROXY => '',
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
        $status = (int) curl_getinfo($handle, CURLINFO_RESPONSE_CODE);
        curl_close($handle);
        if ($oversize) {
            throw new SocialHttpException(SocialHttpException::TOO_LARGE, $status);
        }
        if ($ok === false || $errno !== 0) {
            throw new SocialHttpException(self::CATEGORIES[$errno] ?? '请求失败', $status);
        }

        return [$status, $data];
    }
}
