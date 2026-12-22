<?php

declare(strict_types=1);

namespace app\system\ip;

use app\framework\ip\Area;
use app\framework\ip\AreaUtils;
use app\framework\ip\IPUtils;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use app\framework\web\WebSecurity;
use OpenApi\Attributes as OA;
use think\Response;

final class AreaController
{
    /**
     * 获得地区树（AreaController#getAreaTree）：中国的下级节点，每个节点 id、name、children，叶子的 children 为空数组
     * （BeanUtils.toBean 复制 Area 的空列表）。只要求登录。
     */
    #[ResponseVO(AreaController::class, 'toNodes')]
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
     * 获得 IP 对应的地区名（AreaController#getAreaByIp）：IP 查到的地区编号不在 area.csv 里时返回「未知」，否则返回
     * AreaUtils#format 的名称。IP 不合法（含 IPv6、空串）或 ip2region 区域不是整数时 IPUtils 抛异常，按系统异常返回
     * （同 Java）。只要求登录。
     */
    #[OA\Parameter(name: 'ip', in: 'query', required: true, schema: new OA\Schema(type: 'string'))]
    #[ResponseVO('string')]
    public function getAreaByIp(HttpRequest $request): Response
    {
        $ip = $request->parameters()->requiredString('ip');
        WebSecurity::authorize($request);
        $area = IPUtils::getArea($ip);

        return Responses::success($area === null ? '未知' : AreaUtils::format($area->id));
    }

    /**
     * 地区节点（AreaNodeRespVO、AppAreaNodeRespVO 的字段相同）。
     *
     * @param list<Area> $areas
     * @return list<array{id: int, name: string, children: list<mixed>}>
     */
    public static function toNodes(array $areas): array
    {
        return array_map(static fn(Area $area): array => [
            'id' => $area->id,
            'name' => $area->name,
            'children' => self::toNodes($area->children),
        ], $areas);
    }
}
