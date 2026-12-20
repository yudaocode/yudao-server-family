<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class AuthQrcodePollReqVO
{
    private const array TYPES = [
        'qrcodeId' => 'string',
        'secret' => 'string',
    ];

    public function __construct(
        public string $qrcodeId,
        public string $secret,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'qrcodeId' => [
                Validation::notEmpty('二维码编号不能为空'),
                Validation::pattern(AuthQrcodeConfirmReqVO::ID_PATTERN, '二维码编号格式不正确'),
            ],
            'secret' => [
                Validation::notEmpty('领取凭证不能为空'),
                Validation::pattern(AuthQrcodeConfirmReqVO::ID_PATTERN, '领取凭证格式不正确'),
            ],
        ]);

        return new self((string) $data['qrcodeId'], (string) $data['secret']);
    }
}
