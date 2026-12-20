<?php

declare(strict_types=1);

namespace app\infra\job;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class JobSaveReqVO
{
    private const array TYPES = [
        'id' => 'long',
        'name' => 'string',
        'handlerName' => 'string',
        'handlerParam' => 'string',
        'cronExpression' => 'string',
        'retryCount' => 'int',
        'retryInterval' => 'int',
        'monitorTimeout' => 'int',
    ];

    public function __construct(
        public ?int $id,
        public string $name,
        public string $handlerName,
        public ?string $handlerParam,
        public string $cronExpression,
        public int $retryCount,
        public int $retryInterval,
        public ?int $monitorTimeout,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'name' => [Validation::notEmpty('任务名称不能为空')],
            'handlerName' => [Validation::notEmpty('处理器的名字不能为空')],
            'cronExpression' => [Validation::notEmpty('CRON 表达式不能为空')],
            'retryCount' => [Validation::notNull('重试次数不能为空')],
            'retryInterval' => [Validation::notNull('重试间隔不能为空')],
        ]);

        return new self(
            $data['id'],
            (string) $data['name'],
            (string) $data['handlerName'],
            $data['handlerParam'],
            (string) $data['cronExpression'],
            (int) $data['retryCount'],
            (int) $data['retryInterval'],
            $data['monitorTimeout'],
        );
    }
}
