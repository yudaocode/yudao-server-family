<?php

declare(strict_types=1);

namespace app\system\notice;

use app\framework\common\exception\ServiceException;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 通知公告（Java NoticeServiceImpl）。推送在 NoticeController#push，经 Channel 交给网关。
 */
final class NoticeService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly NoticeRepository $repository,
    ) {}

    /**
     * NoticeServiceImpl#createNotice：请求里的字段照写（BeanUtils 同名复制，含 id）；status 为 null 时取列默认值 0，
     * 金仓允许空正文，创建时统一按 MySQL、PostgreSQL 的非空约束返回系统异常。
     */
    public function createNotice(TenantScope $tenant, ?int $operator, NoticeSaveReqVO $req): int
    {
        if ($req->content === null) {
            throw new \RuntimeException('system_notice.content 不能为 null');
        }
        return $this->repository->insert($this->conn, $tenant, [
            'id' => $req->id, 'title' => $req->title, 'type' => $req->type, 'content' => $req->content, 'status' => $req->status,
        ], $operator);
    }

    /**
     * NoticeServiceImpl#updateNotice：id 为 null 时跳过存在校验，updateById 也不更新任何行；只写非 null 的字段。
     */
    public function updateNotice(TenantScope $tenant, ?int $operator, NoticeSaveReqVO $req): void
    {
        if ($req->id === null) {
            return;
        }
        $this->validateNoticeExists($tenant, $req->id);
        $values = ['title' => $req->title, 'type' => $req->type];
        if ($req->content !== null) {
            $values['content'] = $req->content;
        }
        if ($req->status !== null) {
            $values['status'] = $req->status;
        }
        $this->repository->updateById($this->conn, $tenant, $req->id, $values, $operator);
    }

    public function deleteNotice(TenantScope $tenant, ?int $operator, int $id): void
    {
        $this->validateNoticeExists($tenant, $id);
        $this->repository->deleteByIds($this->conn, $tenant, [$id], $operator);
    }

    /**
     * NoticeServiceImpl#deleteNoticeList：不校验是否存在；null 成员匹配不到行。
     *
     * @param list<int> $ids
     */
    public function deleteNoticeList(TenantScope $tenant, ?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $tenant, $ids, $operator);
    }

    public function getNotice(TenantScope $tenant, int $id): ?NoticeDO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * @return array{0: int, 1: list<NoticeDO>}
     */
    public function getNoticePage(TenantScope $tenant, PageParam $page, ?string $title, ?int $status): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $page, $title, $status);
    }

    private function validateNoticeExists(TenantScope $tenant, int $id): void
    {
        if ($this->repository->selectById($this->conn, $tenant, $id) === null) {
            throw ServiceException::of(ErrorCode::noticeNotFound());
        }
    }
}
