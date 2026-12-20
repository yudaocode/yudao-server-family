<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\excel\DictLookup;
use think\db\ConnectionInterface;

/**
 * Excel 字典列的数据来源（Java DictFrameworkUtils 经 DictDataApi#getDictDataList）：该类型全部状态的数据，按 sort 排序后取第一条
 * 匹配。同一次导出里每个字典类型只查一次库。
 */
final class ExcelDictLookup implements DictLookup
{
    /** @var array<string, list<DictDataDO>> */
    private array $cache = [];

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly DictDataService $service,
    ) {}

    public function label(string $dictType, string $value): ?string
    {
        foreach ($this->dataOf($dictType) as $data) {
            if ($data->value === $value) {
                return $data->label;
            }
        }

        return null;
    }

    public function value(string $dictType, string $label): ?string
    {
        foreach ($this->dataOf($dictType) as $data) {
            if ($data->label === $label) {
                return $data->value;
            }
        }

        return null;
    }

    /**
     * @return list<DictDataDO>
     */
    private function dataOf(string $dictType): array
    {
        return $this->cache[$dictType] ??= $this->service->getDictDataListByDictType($this->conn, $dictType);
    }
}
