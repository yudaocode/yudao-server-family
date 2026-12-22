<?php

declare(strict_types=1);

namespace app\system\ip;

use app\framework\ip\Area;
use app\framework\ip\AreaUtils;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\framework\web\ResponseVO;
use think\Response;

final class AppAreaController
{
    /**
     * 获得地区树（AppAreaController#getAreaTree）：与管理端相同，中国的下级节点 id、name、children。@PermitAll，
     * 不忽略租户（没传租户编号时由 WebSecurity 返回 400）。
     */
    #[ResponseVO(AreaController::class, 'toNodes')]
    public function getAreaTree(HttpRequest $request): Response
    {
        $china = AreaUtils::getArea(Area::ID_CHINA);
        if ($china === null) {
            throw new \RuntimeException('获取不到中国');
        }

        return Responses::success(AreaController::toNodes($china->children));
    }
}
