<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class MailTemplateSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'code' => 'string',
        'accountId' => 'long',
        'nickname' => 'string',
        'title' => 'string',
        'content' => 'string',
        'status' => 'int',
        'remark' => 'string',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $code,
        public int $accountId,
        public ?string $nickname,
        public string $title,
        public string $content,
        public int $status,
        public ?string $remark,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notNull('名称不能为空')],
            'code' => [Validation::notNull('模版编号不能为空')],
            'accountId' => [Validation::notNull('发送的邮箱账号编号不能为空')],
            'title' => [Validation::notEmpty('标题不能为空')],
            'content' => [Validation::notEmpty('内容不能为空')],
            'status' => [Validation::notNull('状态不能为空')],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            (string) $data['code'],
            (int) $data['accountId'],
            $data['nickname'],
            (string) $data['title'],
            (string) $data['content'],
            (int) $data['status'],
            $data['remark'],
        );
    }
}
