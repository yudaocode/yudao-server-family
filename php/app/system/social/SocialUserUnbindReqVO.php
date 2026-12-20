<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\web\json\JsonBody;

final readonly class SocialUserUnbindReqVO
{
    private const array TYPES = [
        'type' => 'int',
        'openid' => 'string',
    ];

    public function __construct(
        public ?int $type,
        public ?string $openid,
    ) {}

    /**
     * 接口参数没有 @Valid，不校验。
     */
    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);

        return new self($data['type'], $data['openid']);
    }
}
