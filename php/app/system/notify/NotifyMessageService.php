<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\tenant\TenantScope;
use app\framework\web\binding\LongList;
use app\framework\web\PageParam;
use think\db\ConnectionInterface;

/**
 * 站内信消息（Java NotifyMessageServiceImpl）。
 */
final class NotifyMessageService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly NotifyMessageRepository $repository,
    ) {}

    public function getNotifyMessage(TenantScope $tenant, int $id): ?NotifyMessageDO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyMessageDO>}
     */
    public function getNotifyMessagePage(TenantScope $tenant, PageParam $page, ?int $userId, ?int $userType, ?string $templateCode, ?int $templateType, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $page, $userId, $userType, $templateCode, $templateType, $createTime);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyMessageDO>}
     */
    public function getMyNotifyMessagePage(TenantScope $tenant, PageParam $page, ?bool $readStatus, array $createTime, int $userId, int $userType): array
    {
        return $this->repository->selectMyPage($this->conn, $tenant, $page, $readStatus, $createTime, $userId, $userType);
    }

    /**
     * NotifyMessageMapper#selectUnreadListByUserIdAndUserType：BaseMapperX#selectListLimitN 对负数抛
     * IllegalArgumentException（系统异常），0 时直接返回空列表。
     *
     * @return list<NotifyMessageDO>
     */
    public function getUnreadNotifyMessageList(TenantScope $tenant, int $userId, int $userType, int $size): array
    {
        if ($size < 0) {
            throw new \InvalidArgumentException('limit 不能为负数');
        }
        if ($size === 0) {
            return [];
        }

        return $this->repository->selectUnreadList($this->conn, $tenant, $userId, $userType, $size);
    }

    public function getUnreadNotifyMessageCount(TenantScope $tenant, int $userId, int $userType): int
    {
        return $this->repository->selectUnreadCount($this->conn, $tenant, $userId, $userType);
    }

    /**
     * NotifyMessageMapper#updateListRead(ids, userId, userType)：只改当前用户未读的消息；null 成员匹配不到行；空集合时
     * `in(id, ids)` 生成 `IN ()`，数据库报语法错误（系统异常）。
     *
     * 只有 null 成员时（如 `ids=,`）`IN (NULL, NULL)` 匹配不到行，不写库、照常成功。
     */
    public function updateNotifyMessageRead(TenantScope $tenant, ?int $operator, LongList $ids, int $userId, int $userType): void
    {
        if ($ids->values === []) {
            if ($ids->hasNull()) {
                return;
            }

            throw new \RuntimeException('标记已读的编号集合为空，生成的 IN () 语法错误');
        }
        $this->repository->updateRead($this->conn, $tenant, $ids->values, $userId, $userType, $operator);
    }

    public function updateAllNotifyMessageRead(TenantScope $tenant, ?int $operator, int $userId, int $userType): void
    {
        $this->repository->updateRead($this->conn, $tenant, null, $userId, $userType, $operator);
    }
}
