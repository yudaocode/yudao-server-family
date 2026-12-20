<?php

declare(strict_types=1);

namespace app\infra\sse;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class SseDemoSendReqVO
{
    private const array TYPES = [
        'toUserId' => 'long',
        'text' => 'string',
    ];

    public function __construct(
        public ?int $toUserId,
        public string $text,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'text' => [
                Validation::notEmpty('消息内容不能为空'),
                Validation::length(0, 500, '消息内容不能超过 500 个字符'),
            ],
        ]);

        return new self($data['toUserId'], (string) $data['text']);
    }
}
