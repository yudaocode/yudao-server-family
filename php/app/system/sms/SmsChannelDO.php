<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\db\Db;

/**
 * system_sms_channel 的一行（Java SmsChannelDO，@TenantIgnore）。
 */
final readonly class SmsChannelDO
{
    public function __construct(
        public int $id,
        public string $signature,
        public string $code,
        public int $status,
        public ?string $remark,
        public string $apiKey,
        public ?string $apiSecret,
        public ?string $callbackUrl,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['signature'],
            (string) $row['code'],
            (int) $row['status'],
            $row['remark'] === null ? null : (string) $row['remark'],
            (string) $row['api_key'],
            $row['api_secret'] === null ? null : (string) $row['api_secret'],
            $row['callback_url'] === null ? null : (string) $row['callback_url'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * SmsChannelRespVO。
     *
     * @return array{
     *     id: int, signature: string, code: string, status: int, remark: ?string, apiKey: string, apiSecret: ?string,
     *     callbackUrl: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'signature' => $this->signature,
            'code' => $this->code,
            'status' => $this->status,
            'remark' => $this->remark,
            'apiKey' => $this->apiKey,
            'apiSecret' => $this->apiSecret,
            'callbackUrl' => $this->callbackUrl,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * SmsChannelSimpleRespVO。
     *
     * @return array{id: int, signature: string, code: string}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'signature' => $this->signature, 'code' => $this->code];
    }
}
