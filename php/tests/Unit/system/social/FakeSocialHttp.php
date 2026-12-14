<?php

declare(strict_types=1);

namespace tests\Unit\system\social;

use app\system\social\provider\SocialHttp;

/**
 * 代替各平台的传输：记录每次请求的方法、地址、Host、请求头与请求体，响应由 handler 决定（返回 [状态码, 响应体] 或抛出
 * SocialHttpException）。
 */
final class FakeSocialHttp implements SocialHttp
{
    /** @var list<array{method: string, url: string, path: string, query: array<string, string>, rawQuery: string, host: string, headers: array<string, string>, body: ?string}> */
    public array $calls = [];

    /**
     * @param \Closure(string, array<string, string>, ?string): array{0: int, 1: string} $handler 参数为路径、查询参数、请求体
     */
    public function __construct(private readonly \Closure $handler) {}

    public function request(string $method, string $url, string $host, array $headers, ?string $body): array
    {
        $path = (string) parse_url($url, PHP_URL_PATH);
        $rawQuery = (string) parse_url($url, PHP_URL_QUERY);
        parse_str($rawQuery, $parsed);
        $query = [];
        foreach ($parsed as $key => $value) {
            $query[(string) $key] = is_string($value) ? $value : '';
        }
        $named = [];
        foreach ($headers as [$name, $value]) {
            $named[strtolower($name)] = $value;
        }
        $this->calls[] = [
            'method' => $method, 'url' => $url, 'path' => $path, 'query' => $query, 'rawQuery' => $rawQuery,
            'host' => $host, 'headers' => $named, 'body' => $body,
        ];

        return ($this->handler)($path, $query, $body);
    }

    public function called(string $path): bool
    {
        foreach ($this->calls as $call) {
            if ($call['path'] === $path) {
                return true;
            }
        }

        return false;
    }
}
