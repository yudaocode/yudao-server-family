<?php

declare(strict_types=1);

namespace app\infra\codegen;

use app\framework\web\json\JsonBody;
use app\framework\web\Validation;

final readonly class CodegenCreateListReqVO
{
    private const array TYPES = ['dataSourceConfigId' => 'long', 'tableNames' => 'strings'];

    /**
     * @param list<string|null> $tableNames
     */
    public function __construct(
        public int $dataSourceConfigId,
        public array $tableNames,
    ) {}

    public static function fromJson(\stdClass $body): self
    {
        $data = JsonBody::bind($body, self::TYPES);
        Validation::check($data, [
            'dataSourceConfigId' => [Validation::notNull('数据源配置的编号不能为空')],
            'tableNames' => [Validation::notNull('表名数组不能为空')],
        ]);
        /** @var list<string|null> $tableNames */
        $tableNames = $data['tableNames'];

        return new self((int) $data['dataSourceConfigId'], $tableNames);
    }
}
