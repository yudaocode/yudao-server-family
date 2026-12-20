<?php

declare(strict_types=1);

namespace app\system\auth;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class AuthQrcodeConfirmReqVO
{
    public const string ID_PATTERN = '/^[a-f0-9]{32}\z/';

    private const array TYPES = [
        'qrcodeId' => 'string',
    ];

    public function __construct(public string $qrcodeId) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'qrcodeId' => [
                Validation::notEmpty('二维码编号不能为空'),
                Validation::pattern(self::ID_PATTERN, '二维码编号格式不正确'),
            ],
        ]);

        return new self((string) $data['qrcodeId']);
    }
}
