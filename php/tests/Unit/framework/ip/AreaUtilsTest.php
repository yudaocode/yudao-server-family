<?php

declare(strict_types=1);

namespace tests\Unit\framework\ip;

use app\framework\ip\Area;
use app\framework\ip\AreaUtils;
use PHPUnit\Framework\TestCase;

final class AreaUtilsTest extends TestCase
{
    public function testTreeMatchesJavaAreaCsv(): void
    {
        $global = AreaUtils::getArea(Area::ID_GLOBAL);
        $china = AreaUtils::getArea(Area::ID_CHINA);
        self::assertNotNull($global);
        self::assertNotNull($china);
        self::assertSame('全球', $global->name);
        self::assertSame($global, $china->parent);
        self::assertSame(['中国', '蒙古'], [$global->children[0]->name, $global->children[1]->name]);

        $provinces = $china->children;
        self::assertCount(34, $provinces);
        self::assertSame(['台湾省', '香港特别行政区', '澳门特别行政区'], array_map(static fn(Area $a): string => $a->name, array_slice($provinces, -3)));
        $beijing = $provinces[0];
        self::assertSame([110000, '北京市', 2], [$beijing->id, $beijing->name, $beijing->type]);
        $city = $beijing->children[0];
        self::assertSame([110100, '北京市', 3], [$city->id, $city->name, $city->type]);
        self::assertCount(16, $city->children);
        self::assertSame([110101, '东城区', 4, []], [$city->children[0]->id, $city->children[0]->name, $city->children[0]->type, $city->children[0]->children]);
        self::assertSame(3798, self::countNodes($provinces));
        self::assertNull(AreaUtils::getArea(-1));
    }

    public function testMissingParentFailsLikeJava(): void
    {
        $file = tempnam(sys_get_temp_dir(), 'area');
        self::assertIsString($file);
        try {
            file_put_contents($file, "id,name,type,parentId\n1,中国,1,0\n110000,北京市,2,9\n");
            $this->expectException(\RuntimeException::class);
            $this->expectExceptionMessage('北京市 的父节点不存在或与自己相同');
            AreaUtils::load($file);
        } finally {
            unlink($file);
        }
    }

    /**
     * @param list<Area> $areas
     */
    private static function countNodes(array $areas): int
    {
        $total = 0;
        foreach ($areas as $area) {
            $total += 1 + self::countNodes($area->children);
        }

        return $total;
    }
}
