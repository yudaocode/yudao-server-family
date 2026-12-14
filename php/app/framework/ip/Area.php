<?php

declare(strict_types=1);

namespace app\framework\ip;

/**
 * 地区节点（Java framework.ip.core.Area）：type 取 AreaTypeEnum 的值（1 国家、2 省份、3 城市、4 地区）。
 * children 按 area.csv 的行序；构建完成后不再修改。
 */
final class Area
{
    /** 编号 - 全球，即根目录 */
    public const int ID_GLOBAL = 0;

    /** 编号 - 中国 */
    public const int ID_CHINA = 1;

    /** @var list<Area> */
    public array $children = [];

    public ?Area $parent = null;

    public function __construct(
        public readonly int $id,
        public readonly string $name,
        public readonly int $type,
    ) {}
}
