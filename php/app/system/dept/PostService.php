<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\common\enums\CommonStatus;
use app\framework\common\exception\ServiceException;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 岗位（Java PostServiceImpl）。
 */
final class PostService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly PostRepository $repository,
    ) {}

    public function createPost(TenantScope $tenant, ?int $operator, PostSaveReqVO $req): int
    {
        $this->validatePostForCreateOrUpdate($tenant, null, $req->name, $req->code);
        if ($req->status === null) {
            // Java 插入 status 为 null 的岗位时违反 NOT NULL，按系统异常返回
            throw new \RuntimeException('system_post.status 不能为 null');
        }

        return $this->repository->insert($this->conn, $tenant, [
            'id' => $req->id, 'name' => $req->name, 'code' => $req->code, 'sort' => $req->sort, 'status' => $req->status, 'remark' => $req->remark,
        ], $operator);
    }

    /**
     * PostServiceImpl#updatePost：只写非 null 的字段。
     */
    public function updatePost(TenantScope $tenant, ?int $operator, PostSaveReqVO $req): void
    {
        $this->validatePostForCreateOrUpdate($tenant, $req->id, $req->name, $req->code);
        if ($req->id === null) {
            return;
        }
        $values = ['name' => $req->name, 'code' => $req->code, 'sort' => $req->sort];
        if ($req->status !== null) {
            $values['status'] = $req->status;
        }
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateById($this->conn, $tenant, $req->id, $values, $operator);
    }

    public function deletePost(TenantScope $tenant, ?int $operator, int $id): void
    {
        $this->validatePostExists($tenant, $id);
        $this->repository->deleteByIds($this->conn, $tenant, [$id], $operator);
    }

    /**
     * PostServiceImpl#deletePostList：不校验是否存在；null 成员匹配不到行。
     *
     * @param list<int> $ids
     */
    public function deletePostList(TenantScope $tenant, ?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $tenant, $ids, $operator);
    }

    public function getPost(TenantScope $tenant, int $id): ?PostDO
    {
        return $this->repository->selectById($this->conn, $tenant, $id);
    }

    /**
     * 开启的岗位，按 sort 稳定排序（PostController#getSimplePostList）。
     *
     * @return list<PostDO>
     */
    public function getSimplePostList(TenantScope $tenant): array
    {
        $rows = $this->repository->selectListByStatus($this->conn, $tenant, CommonStatus::ENABLE);
        usort($rows, static fn(PostDO $a, PostDO $b): int => $a->sort <=> $b->sort);

        return $rows;
    }

    /**
     * @return array{0: int, 1: list<PostDO>}
     */
    public function getPostPage(TenantScope $tenant, PageParam $page, ?string $code, ?string $name, ?int $status): array
    {
        return $this->repository->selectPage($this->conn, $tenant, $page, $code, $name, $status);
    }

    /**
     * PostServiceImpl#getPostList(ids)：按主键升序。
     *
     * @param list<int> $ids
     * @return list<PostDO>
     */
    public function getPostList(ConnectionInterface $conn, TenantScope $tenant, array $ids): array
    {
        return $this->repository->selectByIds($conn, $tenant, $ids);
    }

    /**
     * PostServiceImpl#validatePostList：每个岗位存在且开启。
     *
     * @param list<int> $ids
     */
    public function validatePostList(ConnectionInterface $conn, TenantScope $tenant, array $ids): void
    {
        if ($ids === []) {
            return;
        }
        $byId = [];
        foreach ($this->repository->selectByIds($conn, $tenant, $ids) as $post) {
            $byId[$post->id] = $post;
        }
        foreach ($ids as $id) {
            $post = $byId[$id] ?? null;
            if ($post === null) {
                throw ServiceException::of(ErrorCode::postNotFound());
            }
            if ($post->status !== CommonStatus::ENABLE) {
                throw ServiceException::of(ErrorCode::postNotEnable(), $post->name);
            }
        }
    }

    private function validatePostForCreateOrUpdate(TenantScope $tenant, ?int $id, string $name, string $code): void
    {
        $this->validatePostExists($tenant, $id);
        $found = $this->repository->selectByName($this->conn, $tenant, $name);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::postNameDuplicate());
        }
        $found = $this->repository->selectByCode($this->conn, $tenant, $code);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::postCodeDuplicate());
        }
    }

    private function validatePostExists(TenantScope $tenant, ?int $id): void
    {
        if ($id !== null && $this->repository->selectById($this->conn, $tenant, $id) === null) {
            throw ServiceException::of(ErrorCode::postNotFound());
        }
    }
}
