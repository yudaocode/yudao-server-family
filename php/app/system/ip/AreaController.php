<?php

declare(strict_types=1);

namespace app\system\ip;

use app\framework\exception\GlobalErrorCode;
use app\framework\exception\ServiceException;
use app\framework\ip\Area;
use app\framework\ip\AreaUtils;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\WebSecurity;
use think\Response;

final class AreaController
{
    /**
     * 获得地区树（AreaController#getAreaTree）：中国的下级节点，每个节点 id、name、children，叶子的 children 为空数组
     * （BeanUtils.toBean 复制 Area 的空列表）。只要求登录。
     */
    public function getAreaTree(HttpRequest $request): Response
    {
        WebSecurity::authorize($request);
        $china = AreaUtils::getArea(Area::ID_CHINA);
        if ($china === null) {
            throw new \RuntimeException('获取不到中国');
        }

        return Responses::success(self::toNodes($china->children));
    }

    /**
     * 获得 IP 对应的地区名（AreaController#getAreaByIp）：IP 库的读取方式待定（php/AGENTS.md 第 12 节），先照 Java
     * 校验必填的 ip，再返回 501。
     */
    public function getAreaByIp(HttpRequest $request): Response
    {
        $request->parameters()->requiredString('ip');
        WebSecurity::authorize($request);

        throw ServiceException::of(GlobalErrorCode::notImplemented());
    }

    /**
     * @param list<Area> $areas
     * @return list<array{id: int, name: string, children: list<mixed>}>
     */
    private static function toNodes(array $areas): array
    {
        return array_map(static fn(Area $area): array => [
            'id' => $area->id,
            'name' => $area->name,
            'children' => self::toNodes($area->children),
        ], $areas);
    }
}
