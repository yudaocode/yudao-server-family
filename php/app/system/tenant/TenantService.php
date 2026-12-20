<?php

declare(strict_types=1);

namespace app\system\tenant;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 租户：登录前的租户查询与框架的租户校验（Java TenantServiceImpl）。
 *
 * 与 Java 的差异：Java 的 TenantFrameworkServiceImpl 缓存租户校验结果 1 分钟，这里每次查库。
 */
final class TenantService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly TenantRepository $repository,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * TenantServiceImpl#getTenantByName：只看未删除的租户，不看状态与过期时间；多于一行时按系统异常。
     */
    public function getTenantByName(string $name): ?TenantDO
    {
        $rows = $this->repository->selectByName($this->conn, $name);
        if (count($rows) > 1) {
            throw new \RuntimeException('租户名对应多条记录');
        }

        return $rows[0] ?? null;
    }

    /**
     * @return list<TenantDO>
     */
    public function getTenantListByStatus(int $status): array
    {
        return $this->repository->selectListByStatus($this->conn, $status);
    }

    /**
     * TenantServiceImpl#getTenantByWebsite：取第一个匹配的租户。
     */
    public function getTenantByWebsite(string $website): ?TenantDO
    {
        return $this->repository->selectListByWebsite($this->conn, $website)[0] ?? null;
    }

    /**
     * TenantServiceImpl#validTenant：存在、未禁用、未过期。
     */
    public function validTenant(int $id): void
    {
        $tenant = $this->repository->selectById($this->conn, $id);
        if ($tenant === null) {
            throw ServiceException::of(ErrorCode::tenantNotExists());
        }
        if ($tenant->status === CommonStatus::DISABLE) {
            throw ServiceException::of(ErrorCode::tenantDisable(), $tenant->name);
        }
        if ($this->config->now() > $tenant->expireTime) {
            throw ServiceException::of(ErrorCode::tenantExpire(), $tenant->name);
        }
    }
}
