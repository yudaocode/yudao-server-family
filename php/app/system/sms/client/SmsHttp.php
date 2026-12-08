<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 渠道请求的传输：发一次请求并返回响应体文本，不看状态码（同 Hutool HttpUtils#post、get）。失败时抛 ChannelException。
 */
interface SmsHttp
{
    /**
     * @param string $host 请求的 Host（签名里用到的值；生产实现与 URL 的主机相同）
     * @param list<array{0: string, 1: string}> $headers 按顺序发送，头名保持大小写
     * @param string|null $body null 表示没有请求体（GET）
     */
    public function request(string $method, string $url, string $host, array $headers, ?string $body): string;
}
