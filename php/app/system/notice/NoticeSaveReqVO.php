<?php

declare(strict_types=1);

namespace app\system\notice;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class NoticeSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'title' => 'string',
        'type' => 'int',
        'content' => 'string',
        'status' => 'int',
    ];

    public function __construct(
        public ?int $id,
        public string $title,
        public int $type,
        public ?string $content,
        public ?int $status,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'title' => [
                Validation::notBlank('公告标题不能为空'),
                Validation::length(0, 50, '公告标题不能超过50个字符'),
            ],
            'type' => [Validation::notNull('公告类型不能为空')],
        ]);

        return new self($data['id'], (string) $data['title'], (int) $data['type'], $data['content'], $data['status']);
    }
}
