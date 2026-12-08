<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\system\sms\client\SmsHttp;

/**
 * 假渠道：记录每次请求，按 $respond 回复响应体文本（默认空 JSON 对象）。
 */
final class FakeSmsHttp implements SmsHttp
{
    /** @var list<array{method: string, url: string, host: string, headers: array<string, string>, body: ?string}> */
    public array $requests = [];

    /** @var \Closure(): string */
    public \Closure $respond;

    public function __construct(string $response = '{}')
    {
        $this->reply($response);
    }

    public function reply(string $response): void
    {
        $this->respond = static fn(): string => $response;
    }

    public function request(string $method, string $url, string $host, array $headers, ?string $body): string
    {
        $map = [];
        foreach ($headers as [$name, $value]) {
            $map[$name] = $value;
        }
        $this->requests[] = ['method' => $method, 'url' => $url, 'host' => $host, 'headers' => $map, 'body' => $body];

        return ($this->respond)();
    }

    /**
     * @return array{method: string, url: string, host: string, headers: array<string, string>, body: ?string}
     */
    public function last(): array
    {
        $last = $this->requests[count($this->requests) - 1] ?? null;
        if ($last === null) {
            throw new \LogicException('渠道没有收到请求');
        }

        return $last;
    }
}
