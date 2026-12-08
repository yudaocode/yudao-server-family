<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_sms_code（SmsCodeMapper）：@TenantIgnore，查询不带租户条件；签发租户由 Service 写入 tenant_id 并在认领时比对。
 */
final class SmsCodeRepository
{
    public const string TABLE = 'system_sms_code';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    /**
     * SmsCodeMapper#selectLastByMobile：手机号（与场景）最新的一条。
     */
    public function selectLastByMobile(ConnectionInterface $conn, string $mobile, ?int $scene): ?SmsCodeDO
    {
        $query = $this->query($conn)->where('mobile', '=', $mobile);
        if ($scene !== null) {
            $query = $query->where('scene', '=', $scene);
        }
        $row = $query->order('id', 'desc')->limit(1)->select()->toArray()[0] ?? null;

        return $row === null ? null : SmsCodeDO::fromRow($row, $this->config->zone());
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * 按「未使用」条件认领：同时带手机号、场景与签发租户，返回受影响的行数（并发认领时只有一个为 1）。
     */
    public function claim(ConnectionInterface $conn, SmsCodeDO $code, string $usedIp, ?int $operator): int
    {
        $now = $this->config->now();
        $query = $this->query($conn)->where('id', '=', $code->id)->where('used', '=', 0)->where('tenant_id', '=', $code->tenantId)
            ->where('mobile', '=', $code->mobile)->where('scene', '=', $code->scene);

        return Db::updateRow($query, ['used' => 1, 'used_time' => Db::formatTime($now), 'used_ip' => $usedIp], $operator, $now);
    }
}
