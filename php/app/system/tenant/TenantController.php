<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\exception\ServiceException;
use app\framework\web\HttpRequest;
use app\framework\web\Responses;
use app\system\Enums;
use think\Response;

final class TenantController
{
    /** TenantController#getTenantByWebsite 的 @Pattern。 */
    private const string WEBSITE_PATTERN = '/^[a-zA-Z0-9.-]+(:[0-9]{1,5})?\z/';

    public function __construct(private readonly TenantService $service) {}

    public function getTenantIdByName(HttpRequest $request): Response
    {
        $name = $request->parameters()->requiredString('name');
        $tenant = $this->service->getTenantByName($name);

        return Responses::success($tenant?->id);
    }

    public function getTenantSimpleList(HttpRequest $request): Response
    {
        $list = array_map(
            static fn(TenantDO $tenant): array => self::respVO($tenant),
            $this->service->getTenantListByStatus(Enums::STATUS_ENABLE),
        );

        return Responses::success($list);
    }

    public function getTenantByWebsite(HttpRequest $request): Response
    {
        $website = $request->parameters()->requiredString('website');
        if (preg_match(self::WEBSITE_PATTERN, $website) !== 1) {
            throw ServiceException::invalidParam('网站域名格式不正确');
        }
        $tenant = $this->service->getTenantByWebsite($website);
        if ($tenant === null || $tenant->status === Enums::STATUS_DISABLE) {
            return Responses::success(null);
        }

        return Responses::success(self::respVO($tenant));
    }

    /**
     * TenantRespVO：登录前接口只填 id、name，其余字段照 Java 输出 null。
     *
     * @return array<string, mixed>
     */
    private static function respVO(TenantDO $tenant): array
    {
        return [
            'id' => $tenant->id,
            'name' => $tenant->name,
            'contactName' => null,
            'contactMobile' => null,
            'status' => null,
            'websites' => null,
            'packageId' => null,
            'expireTime' => null,
            'accountCount' => null,
            'createTime' => null,
        ];
    }
}
