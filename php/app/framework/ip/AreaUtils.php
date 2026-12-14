<?php

declare(strict_types=1);

namespace app\framework\ip;

/**
 * 地区数据（Java framework.ip.core.utils.AreaUtils）：首次使用时读本目录的 area.csv（与 Java 同一份，见 NOTICE），
 * 在本进程内缓存（数据只读，不含租户与用户）。根节点「全球」编号 0；每行 `id,name,type,parentId`，先建全部节点再按
 * 行序挂到父节点下，父节点不存在或与自己相同时初始化失败（同 Java）。
 */
final class AreaUtils
{
    /** AreaTypeEnum 的个数（国家、省份、城市、地区） */
    private const int AREA_TYPE_COUNT = 4;

    /** @var array<int, Area>|null */
    private static ?array $areas = null;

    public static function getArea(int $id): ?Area
    {
        return self::areas()[$id] ?? null;
    }

    /**
     * AreaUtils#format(Integer)：从该地区往上拼名称（空格分隔），最多 4 级（AreaTypeEnum 的个数），遇到全球、中国或没有
     * 父节点时停止，例如「上海市 上海市 静安区」「美国」；编号不存在时为 null。
     */
    public static function format(int $id): ?string
    {
        $area = self::getArea($id);
        if ($area === null) {
            return null;
        }
        $names = [];
        for ($i = 0; $i < self::AREA_TYPE_COUNT; ++$i) {
            array_unshift($names, $area->name);
            $area = $area->parent;
            if ($area === null || $area->id === Area::ID_GLOBAL || $area->id === Area::ID_CHINA) {
                break;
            }
        }

        return implode(' ', $names);
    }

    /**
     * @return array<int, Area>
     */
    private static function areas(): array
    {
        return self::$areas ??= self::load(__DIR__ . '/area.csv');
    }

    /**
     * @return array<int, Area>
     */
    public static function load(string $file): array
    {
        $text = file_get_contents($file);
        if ($text === false) {
            throw new \RuntimeException('AreaUtils 初始化失败：读不到 area.csv');
        }
        $rows = [];
        foreach (preg_split('/\r\n|\n|\r/', $text) ?: [] as $line) {
            if ($line !== '') {
                $rows[] = explode(',', $line);
            }
        }
        array_shift($rows); // 删除表头
        $areas = [Area::ID_GLOBAL => new Area(Area::ID_GLOBAL, '全球', 0)];
        foreach ($rows as $row) {
            if (count($row) !== 4) {
                throw new \RuntimeException('AreaUtils 初始化失败：列数不是 4');
            }
            $area = new Area(self::int($row[0]), $row[1], self::int($row[2]));
            $areas[$area->id] = $area;
        }
        foreach ($rows as $row) {
            $area = $areas[self::int($row[0])];
            $parent = $areas[self::int($row[3])] ?? null;
            if ($parent === null || $parent === $area) {
                throw new \RuntimeException('AreaUtils 初始化失败：' . $area->name . ' 的父节点不存在或与自己相同');
            }
            $area->parent = $parent;
            $parent->children[] = $area;
        }

        return $areas;
    }

    private static function int(string $value): int
    {
        if (preg_match('/^-?\d+$/D', $value) !== 1) {
            throw new \RuntimeException('AreaUtils 初始化失败：编号不是整数');
        }

        return (int) $value;
    }
}
