<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 各渠道客户端的公共部分（同 Go `baseClient`）。
 */
abstract class AbstractSmsClient implements SmsClient
{
    public function __construct(
        protected readonly string $apiKey,
        protected readonly string $apiSecret,
        protected readonly ?string $signature,
        protected readonly ?string $callbackUrl,
        protected readonly SmsClientOptions $options,
    ) {}

    protected function now(): \DateTimeImmutable
    {
        return ($this->options->now)();
    }

    protected function uuid(): string
    {
        return ($this->options->uuid)();
    }

    /**
     * 按 UTC 格式化（Java FastDateFormat 指定 GMT / UTC 时区）。
     */
    protected function utc(string $format): string
    {
        return $this->now()->setTimezone(new \DateTimeZone('UTC'))->format($format);
    }

    /**
     * @param list<array{0: string, 1: string}> $headers
     */
    protected function roundTrip(string $method, string $url, string $host, array $headers, ?string $body): string
    {
        return $this->options->http->request($method, $url, $host, $headers, $body);
    }

    /**
     * roundTrip 之后按 JSONUtil.parseObj 解析，不是 JSON 对象时报固定文案（响应体可能回显请求参数，不进错误）。
     *
     * @param list<array{0: string, 1: string}> $headers
     */
    protected function requestObject(string $method, string $url, string $host, array $headers, ?string $body): JVal
    {
        $text = $this->roundTrip($method, $url, $host, $headers, $body);
        try {
            return HutoolJson::parse($text, false);
        } catch (JavaError) {
            throw new ChannelException(ChannelException::NOT_JSON);
        }
    }

    /**
     * JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。
     *
     * @return list<JVal>
     */
    protected static function parseItemArray(string $text): array
    {
        return array_map(self::castItem(...), HutoolJson::parse($text, true)->items);
    }

    /**
     * 回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。
     */
    protected static function castItem(JVal $item): JVal
    {
        if ($item->kind === JVal::OBJECT) {
            return $item;
        }

        throw JavaError::castToObject(match ($item->kind) {
            JVal::NULL => 'cn.hutool.json.JSONNull',
            JVal::BOOL => 'java.lang.Boolean',
            JVal::STRING => 'java.lang.String',
            JVal::INT => 'java.lang.Integer',
            JVal::DECIMAL => 'java.math.BigDecimal',
            JVal::ARRAY => 'cn.hutool.json.JSONArray',
            default => 'cn.hutool.json.JSONObject',
        });
    }

    protected function receiveTime(JVal $object, string $key): ?\DateTimeImmutable
    {
        return $object->get($key)?->localDateTime($this->options->zone, $this->now());
    }

    /**
     * hmac-sha256 的十六进制。
     */
    protected static function hmacHex(string $key, string $text): string
    {
        return hash_hmac('sha256', $text, $key);
    }
}
