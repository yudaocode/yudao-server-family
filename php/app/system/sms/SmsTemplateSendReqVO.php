<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class SmsTemplateSendReqVO
{
    private const array TYPES = [
        'mobile' => 'string',
        'templateCode' => 'string',
        'templateParams' => 'map',
    ];

    public function __construct(
        public string $mobile,
        public string $templateCode,
        public ?\stdClass $templateParams,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'mobile' => [Validation::notNull('手机号不能为空')],
            'templateCode' => [Validation::notNull('模板编码不能为空')],
        ]);

        return new self((string) $data['mobile'], (string) $data['templateCode'], $data['templateParams']);
    }
}
