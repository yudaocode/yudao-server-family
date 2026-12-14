<?php

declare(strict_types=1);

namespace app\system\social;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;
use think\db\PDOConnection;

/**
 * system_social_user（SocialUserMapper）与 system_social_user_bind（SocialUserBindMapper），都按租户隔离。
 */
final class SocialUserRepository
{
    public const string TABLE = 'system_social_user';
    public const string BIND_TABLE = 'system_social_user_bind';

    /** 社交身份保存锁的锁名表达式（参数：平台、openid）与等待秒数，见 lockIdentity。 */
    public const string IDENTITY_LOCK_NAME = "CONCAT('yudao:social_user:', SHA1(CONCAT(COALESCE(DATABASE(), ''), ':', ?, ':', ?)))";
    private const int IDENTITY_LOCK_WAIT_SECONDS = 10;

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE);
    }

    private function bindQuery(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::BIND_TABLE), self::BIND_TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id, bool $forUpdate = false): ?SocialUserDO
    {
        $query = $this->query($conn, $tenant)->where('id', '=', $id)->limit(1);
        if ($forUpdate) {
            $query->lock(true);
        }

        return $this->rows($query)[0] ?? null;
    }

    /**
     * 同一社交身份（平台 + openid）保存的命名锁（MySQL GET_LOCK，最多等 IDENTITY_LOCK_WAIT_SECONDS 秒）：会话级，与事务无关，
     * 持有到 unlockIdentity 或连接关闭为止。表上只有普通索引 idx_type_openid（Java 同样先查后插），靠它把「按 type + openid
     * 查找 → 更新或插入」在所有进程、实例间串行化。锁名取「库名:平台:openid」的 SHA-1（58 个字符，上限 64），同一服务器
     * 上的多个库互不影响；不含租户，不同租户的同一身份也串行（只多等，不影响结果）。等不到时按系统异常。
     */
    public function lockIdentity(ConnectionInterface $conn, int $type, string $openid): void
    {
        $rows = self::pdo($conn)->query('SELECT GET_LOCK(' . self::IDENTITY_LOCK_NAME . ', ' . self::IDENTITY_LOCK_WAIT_SECONDS . ') AS locked', [$type, $openid]);
        $locked = $rows[0]['locked'] ?? null;
        if ($locked === null || (int) $locked !== 1) {
            throw new \RuntimeException($locked === null ? '获取社交用户保存锁失败' : '等待社交用户保存锁超时');
        }
    }

    /**
     * 释放 lockIdentity 取得的锁。RELEASE_LOCK 不是 1（0：锁被别的连接持有；NULL：本连接已不持有）时抛出，查询失败照常抛出。
     */
    public function unlockIdentity(ConnectionInterface $conn, int $type, string $openid): void
    {
        $rows = self::pdo($conn)->query('SELECT RELEASE_LOCK(' . self::IDENTITY_LOCK_NAME . ') AS released', [$type, $openid]);
        $released = $rows[0]['released'] ?? null;
        if ($released === null || (int) $released !== 1) {
            throw new \RuntimeException('释放社交用户保存锁失败（RELEASE_LOCK 返回 ' . ($released === null ? 'NULL' : (string) $released) . '）');
        }
    }

    private static function pdo(ConnectionInterface $conn): PDOConnection
    {
        if (!$conn instanceof PDOConnection) {
            throw new \LogicException('社交用户保存锁需要 PDO 连接');
        }

        return $conn;
    }

    /**
     * SocialUserMapper#selectByTypeAndOpenid：取编号最小的一条。
     */
    public function selectByTypeAndOpenid(ConnectionInterface $conn, TenantScope $tenant, int $type, string $openid): ?SocialUserDO
    {
        return $this->rows($this->query($conn, $tenant)->where('type', '=', $type)->where('openid', '=', $openid)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * @param list<int> $ids
     * @return list<SocialUserDO>
     */
    public function selectByIds(ConnectionInterface $conn, TenantScope $tenant, array $ids): array
    {
        return $ids === [] ? [] : $this->rows($this->query($conn, $tenant)->whereIn('id', $ids)->order('id'));
    }

    /**
     * SocialUserMapper#selectPage：type 精确，nickname、openid 模糊，createTime 区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<SocialUserDO>}
     */
    public function selectPage(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, ?int $type, ?string $nickname, ?string $openid, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $tenant, $type, $nickname, $openid, $createTime): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn, $tenant), 'type', $type);
            $query = Db::likeIfPresent($query, 'nickname', $nickname);
            $query = Db::likeIfPresent($query, 'openid', $openid);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): SocialUserDO => SocialUserDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * 更新社交用户；values 里值为 null 的列照写 NULL（调用方只放要写的列）。
     *
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, TenantScope $tenant, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn, $tenant)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    // ---------- 绑定 ----------

    /**
     * SocialUserBindMapper#selectByUserTypeAndSocialUserId（selectOne）：最多取两行，由 Service 判断多行。
     *
     * @return list<int> 绑定的用户编号
     */
    public function selectBindUserIds(ConnectionInterface $conn, TenantScope $tenant, int $userType, int $socialUserId): array
    {
        $ids = $this->bindQuery($conn, $tenant)->where('user_type', '=', $userType)->where('social_user_id', '=', $socialUserId)
            ->order('id')->limit(2)->column('user_id');

        return array_values(array_map(static fn(mixed $id): int => (int) $id, $ids));
    }

    /**
     * 用户的全部绑定所指的社交用户编号。
     *
     * @return list<int>
     */
    public function selectBoundSocialUserIds(ConnectionInterface $conn, TenantScope $tenant, int $userId, int $userType): array
    {
        $ids = $this->bindQuery($conn, $tenant)->where('user_id', '=', $userId)->where('user_type', '=', $userType)->column('social_user_id');

        return array_values(array_map(static fn(mixed $id): int => (int) $id, $ids));
    }

    /**
     * SocialUserBindMapper#deleteByUserTypeAndSocialUserId：逻辑删除，只写 deleted（同 Go）。
     */
    public function deleteBindsBySocialUser(ConnectionInterface $conn, TenantScope $tenant, int $userType, int $socialUserId): void
    {
        Db::markDeleted($this->bindQuery($conn, $tenant)->where('user_type', '=', $userType)->where('social_user_id', '=', $socialUserId), self::BIND_TABLE);
    }

    /**
     * SocialUserBindMapper#deleteByUserTypeAndUserIdAndSocialType：逻辑删除，只写 deleted（同 Go）。
     */
    public function deleteBindsByUser(ConnectionInterface $conn, TenantScope $tenant, int $userType, int $userId, int $socialType): void
    {
        Db::markDeleted($this->bindQuery($conn, $tenant)->where('user_type', '=', $userType)->where('user_id', '=', $userId)
            ->where('social_type', '=', $socialType), self::BIND_TABLE);
    }

    public function insertBind(ConnectionInterface $conn, TenantScope $tenant, int $userId, int $userType, int $socialType, int $socialUserId, ?int $operator): void
    {
        Db::insertRow($conn, self::BIND_TABLE, [
            'user_id' => $userId, 'user_type' => $userType, 'social_type' => $socialType, 'social_user_id' => $socialUserId,
            'tenant_id' => $tenant->insertId(),
        ], $operator, $this->config->now());
    }

    /**
     * @return list<SocialUserDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): SocialUserDO => SocialUserDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
