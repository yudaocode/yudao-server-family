<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class NotifyTemplateSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'code' => 'string',
        'type' => 'int',
        'nickname' => 'string',
        'content' => 'string',
        'status' => 'int',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $code,
        public int $type,
        public string $nickname,
        public string $content,
        public int $status,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notEmpty('模版名称不能为空')],
            'code' => [Validation::notNull('模版编码不能为空')],
            'type' => [Validation::notNull('模版类型不能为空')],
            'nickname' => [Validation::notEmpty('发送人名称不能为空')],
            'content' => [Validation::notEmpty('模版内容不能为空')],
            'status' => [Validation::notNull('状态不能为空'), Validation::in([0, 1], '状态必须是 [0, 1]')],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            (string) $data['code'],
            (int) $data['type'],
            (string) $data['nickname'],
            (string) $data['content'],
            (int) $data['status'],
            $data['remark'],
        );
    }
}
