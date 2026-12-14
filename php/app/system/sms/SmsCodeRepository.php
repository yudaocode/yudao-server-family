<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use think\db\BaseQuery;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * system_sms_code（SmsCodeMapper）：@TenantIgnore，查询不带租户条件；签发租户由 Service 写入 tenant_id 并在认领时比对。
 */
final class SmsCodeRepository
{
    public const string TABLE = 'system_sms_code';

    private const string LOCK_NAME = "CONCAT('yudao:sms_code_send:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?)))";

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
     * 同一手机号签发的命名锁（MySQL GET_LOCK，不等待）：会话级，持有到 unlockMobile 或连接关闭为止，没有租期，数据库
     * 再慢也不会被后来的签发抢走。锁名在整个 MySQL 服务器上共享，取「库名:手机号」的 SHA-1，同一服务器上的多个库互不
     * 影响（锁名 60 个字符，上限 64）。FPM 的连接不断线重连（ConnectionFactory），连接断开后后续语句失败，不会在没有
     * 锁的新会话上继续签发。
     */
    public function tryLockMobile(ConnectionInterface $conn, string $mobile): bool
    {
        $rows = self::pdo($conn)->query('SELECT GET_LOCK(' . self::LOCK_NAME . ', 0) AS locked', [$mobile]);
        $locked = $rows[0]['locked'] ?? null;
        if ($locked === null) {
            throw new \RuntimeException('获取短信签发锁失败');
        }

        return (int) $locked === 1;
    }

    public function unlockMobile(ConnectionInterface $conn, string $mobile): void
    {
        self::pdo($conn)->query('SELECT RELEASE_LOCK(' . self::LOCK_NAME . ') AS released', [$mobile]);
    }

    private static function pdo(ConnectionInterface $conn): PDOConnection
    {
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('短信签发锁需要 PDO 连接');
        }

        return $conn;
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
