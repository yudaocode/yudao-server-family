<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\db\enums\DbType;
use app\framework\db\NamedLock;
use think\db\BaseQuery;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * system_sms_code（SmsCodeMapper）：@TenantIgnore，查询不带租户条件；签发租户由 Service 写入 tenant_id 并在认领时比对。
 */
final class SmsCodeRepository
{
    public const string TABLE = 'system_sms_code';

    private const string LOCK_PREFIX = 'yudao:sms_code_send:';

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
     * 同一手机号签发的命名锁（NamedLock，不等待；MySQL GET_LOCK，PostgreSQL 会话级 advisory 锁）：会话级，持有到
     * unlockMobile 或连接关闭为止，没有租期，数据库再慢也不会被后来的签发抢走。键取「库名:手机号」，同一服务器上的多个
     * 库互不影响（MySQL 锁名 60 个字符，上限 64）。FPM 的连接不断线重连（ConnectionFactory），连接断开后后续语句失败，
     * 不会在没有锁的新会话上继续签发。
     */
    public function tryLockMobile(ConnectionInterface $conn, string $mobile): bool
    {
        $locked = NamedLock::get($conn, self::LOCK_PREFIX, $mobile, 0);
        if ($locked === null) {
            throw new \RuntimeException('获取短信签发锁失败');
        }

        return $locked === 1;
    }

    public function unlockMobile(ConnectionInterface $conn, string $mobile): void
    {
        NamedLock::release($conn, self::LOCK_PREFIX, $mobile);
    }

    /**
     * OceanBase 4.4 首次并发 GET_LOCK 同一名字时可能各分配一个锁编号，几个会话都返回成功，取锁后还要 lockMobileRow。
     */
    public function needsMobileRowLock(PDOConnection $conn): bool
    {
        return $conn->getConfig('type') === DbType::MY_SQL
            && str_contains((string) $conn->query('SELECT VERSION() AS version')[0]['version'], 'OceanBase');
    }

    /**
     * 在当前事务里占用由手机号算出的负数主键：插入后马上删除，行锁保留到事务结束，不留行。同一手机号的另一个事务在插入时
     * 等待。写法同定时任务的 JobRepository#lockHandlerRow。
     */
    public function lockMobileRow(PDOConnection $conn, string $mobile): void
    {
        $id = -(int) hexdec(substr(sha1($mobile), 0, 13)) - 1;
        $conn->execute('INSERT INTO ' . self::TABLE . " (id, mobile, code, create_ip, scene, today_index, used) VALUES (?, '', '', '', 0, 0, 0)", [$id]);
        $conn->execute('DELETE FROM ' . self::TABLE . ' WHERE id = ?', [$id]);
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
