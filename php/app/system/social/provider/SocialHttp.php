<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 社交平台的 HTTP 传输。实现不跟随重定向、不走代理，响应体超过 8 MiB 时失败。
 */
interface SocialHttp
{
    /**
     * 发送请求，返回状态码与响应体（不看状态码，3xx 同样按普通响应返回）。
     *
     * @param string $host 平台域名：作为 Host 头发送（测试改发到替身时仍是平台域名）
     * @param list<array{0: string, 1: string}> $headers
     * @return array{0: int, 1: string}
     * @throws SocialHttpException 传输失败，只带固定分类
     */
    public function request(string $method, string $url, string $host, array $headers, ?string $body): array;
}
