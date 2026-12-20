<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class SmsTemplateSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'type' => 'int',
        'status' => 'int',
        'code' => 'string',
        'name' => 'string',
        'content' => 'string',
        'remark' => 'string',
        'apiTemplateId' => 'string',
        'channelId' => 'long',
    ];

    public function __construct(
        public ?int $id,
        public int $type,
        public int $status,
        public string $code,
        public string $name,
        public string $content,
        public ?string $remark,
        public string $apiTemplateId,
        public int $channelId,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'type' => [Validation::notNull('短信类型不能为空')],
            'status' => [Validation::notNull('开启状态不能为空')],
            'code' => [Validation::notNull('模板编码不能为空')],
            'name' => [Validation::notNull('模板名称不能为空')],
            'content' => [Validation::notNull('模板内容不能为空')],
            'apiTemplateId' => [Validation::notNull('短信 API 的模板编号不能为空')],
            'channelId' => [Validation::notNull('短信渠道编号不能为空')],
        ]);

        return new self(
            $data['id'],
            (int) $data['type'],
            (int) $data['status'],
            (string) $data['code'],
            (string) $data['name'],
            (string) $data['content'],
            $data['remark'],
            (string) $data['apiTemplateId'],
            (int) $data['channelId'],
        );
    }
}
