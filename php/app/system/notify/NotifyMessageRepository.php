<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_notify_message 继承 BaseDO（没有 @TenantIgnore），按租户隔离（NotifyMessageMapper）。
 */
final class NotifyMessageRepository
{
    public const string TABLE = 'system_notify_message';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn, TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, TenantScope $tenant, int $id): ?NotifyMessageDO
    {
        $rows = $this->rows($this->query($conn, $tenant)->where('id', '=', $id)->limit(1));

        return $rows[0] ?? null;
    }

    /**
     * NotifyMessageMapper#selectPage(NotifyMessagePageReqVO)：userId、userType、templateType 精确，templateCode 模糊，
     * 创建时间区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyMessageDO>}
     */
    public function selectPage(
        ConnectionInterface $conn,
        TenantScope $tenant,
        PageParam $page,
        ?int $userId,
        ?int $userType,
        ?string $templateCode,
        ?int $templateType,
        array $createTime,
    ): array {
        return $this->page($page, function () use ($conn, $tenant, $userId, $userType, $templateCode, $templateType, $createTime): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn, $tenant), 'user_id', $userId);
            $query = Db::eqIfPresent($query, 'user_type', $userType);
            $query = Db::likeIfPresent($query, 'template_code', $templateCode);
            $query = Db::eqIfPresent($query, 'template_type', $templateType);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        });
    }

    /**
     * NotifyMessageMapper#selectPage(NotifyMessageMyPageReqVO, userId, userType)。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyMessageDO>}
     */
    public function selectMyPage(ConnectionInterface $conn, TenantScope $tenant, PageParam $page, ?bool $readStatus, array $createTime, int $userId, int $userType): array
    {
        return $this->page($page, function () use ($conn, $tenant, $readStatus, $createTime, $userId, $userType): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn, $tenant), 'read_status', $readStatus === null ? null : (int) $readStatus);
            $query = Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);

            return $query->where('user_id', '=', $userId)->where('user_type', '=', $userType);
        });
    }

    /**
     * NotifyMessageMapper#selectUnreadListByUserIdAndUserType（selectListLimitN，按 id 倒序）。
     *
     * @return list<NotifyMessageDO>
     */
    public function selectUnreadList(ConnectionInterface $conn, TenantScope $tenant, int $userId, int $userType, int $size): array
    {
        return $this->rows($this->unread($this->query($conn, $tenant), $userId, $userType)->order('id', 'desc')->limit($size));
    }

    public function selectUnreadCount(ConnectionInterface $conn, TenantScope $tenant, int $userId, int $userType): int
    {
        return (int) $this->unread($this->query($conn, $tenant), $userId, $userType)->count();
    }

    /**
     * NotifyMessageMapper#updateListRead：只改该用户未读的消息；ids 为 null 时改全部。
     *
     * @param list<int>|null $ids
     */
    public function updateRead(ConnectionInterface $conn, TenantScope $tenant, ?array $ids, int $userId, int $userType, ?int $operator): int
    {
        $query = $this->query($conn, $tenant);
        if ($ids !== null) {
            $query = $query->whereIn('id', $ids);
        }
        $now = $this->config->now();

        return Db::updateRow($this->unread($query, $userId, $userType), ['read_status' => 1, 'read_time' => Db::formatTime($now)], $operator, $now);
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, TenantScope $tenant, array $row, ?int $operator): int
    {
        $row['tenant_id'] = $tenant->insertId();

        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    private function unread(BaseQuery $query, int $userId, int $userType): BaseQuery
    {
        return $query->where('user_id', '=', $userId)->where('user_type', '=', $userType)->where('read_status', '=', 0);
    }

    /**
     * @return array{0: int, 1: list<NotifyMessageDO>}
     */
    private function page(PageParam $page, \Closure $build): array
    {
        [$total, $rows] = $page->paginate($build, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): NotifyMessageDO => NotifyMessageDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @return list<NotifyMessageDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): NotifyMessageDO => NotifyMessageDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
