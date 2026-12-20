<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class NotifyTemplateSendReqVO
{
    private const array TYPES = [
        'userId' => 'long',
        'userType' => 'int',
        'templateCode' => 'string',
        'templateParams' => 'map',
    ];

    public function __construct(
        public int $userId,
        public int $userType,
        public string $templateCode,
        public ?\stdClass $templateParams,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'userId' => [Validation::notNull('用户id不能为空')],
            'userType' => [Validation::notNull('用户类型不能为空')],
            'templateCode' => [Validation::notEmpty('模板编码不能为空')],
        ]);

        return new self((int) $data['userId'], (int) $data['userType'], (string) $data['templateCode'], $data['templateParams']);
    }
}
