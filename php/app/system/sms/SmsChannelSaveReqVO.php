<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class SmsChannelSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'signature' => 'string',
        'code' => 'string',
        'status' => 'int',
        'remark' => 'string',
        'apiKey' => 'string',
        'apiSecret' => 'string',
        'callbackUrl' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $signature,
        public string $code,
        public int $status,
        public ?string $remark,
        public string $apiKey,
        public ?string $apiSecret,
        public ?string $callbackUrl,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'signature' => [Validation::notNull('短信签名不能为空')],
            'code' => [Validation::notNull('渠道编码不能为空')],
            'status' => [Validation::notNull('启用状态不能为空')],
            'apiKey' => [Validation::notNull('短信 API 的账号不能为空')],
            'callbackUrl' => [Validation::url('回调 URL 格式不正确')],
        ]);

        return new self(
            $data['id'],
            (string) $data['signature'],
            (string) $data['code'],
            (int) $data['status'],
            $data['remark'],
            (string) $data['apiKey'],
            $data['apiSecret'],
            $data['callbackUrl'],
        );
    }
}
