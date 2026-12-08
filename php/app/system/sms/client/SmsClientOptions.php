<?php

declare(strict_types=1);

namespace app\system\sms\client;

/**
 * 创建客户端时的可替换项（同 Go `ClientOptions`）：传输、回调里 Java LocalDateTime 墙上时间所在的时区、签名用的当前
 * 时间、阿里云签名随机数与钉钉模拟短信的流水号（Java IdUtil.randomUUID、StrUtil.uuid）。
 */
final readonly class SmsClientOptions
{
    /**
     * @param \Closure(): \DateTimeImmutable $now
     * @param \Closure(): string $uuid
     */
    public function __construct(
        public SmsHttp $http,
        public \DateTimeZone $zone,
        public \Closure $now,
        public \Closure $uuid,
    ) {}

    public static function defaults(\DateTimeZone $zone): self
    {
        return new self(
            new CurlSmsHttp(),
            $zone,
            static fn(): \DateTimeImmutable => new \DateTimeImmutable('now', $zone),
            self::randomUuid(...),
        );
    }

    /**
     * UUID.randomUUID().toString()。
     */
    public static function randomUuid(): string
    {
        $bytes = random_bytes(16);
        $bytes[6] = chr(ord($bytes[6]) & 0x0F | 0x40);
        $bytes[8] = chr(ord($bytes[8]) & 0x3F | 0x80);
        $hex = bin2hex($bytes);

        return substr($hex, 0, 8) . '-' . substr($hex, 8, 4) . '-' . substr($hex, 12, 4) . '-' . substr($hex, 16, 4) . '-' . substr($hex, 20);
    }
}
