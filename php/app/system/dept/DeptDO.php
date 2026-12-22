<?php

declare(strict_types=1);

namespace app\system\dept;

use app\framework\db\Db;

/**
 * system_dept 的一行（Java DeptDO，带 tenant_id，受部门数据权限约束）。
 */
final readonly class DeptDO
{
    public const int PARENT_ID_ROOT = 0;

    public function __construct(
        public int $id,
        public string $name,
        public int $parentId,
        public int $sort,
        public ?int $leaderUserId,
        public ?string $phone,
        public ?string $email,
        public int $status,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['name'],
            (int) $row['parent_id'],
            (int) $row['sort'],
            $row['leader_user_id'] === null ? null : (int) $row['leader_user_id'],
            $row['phone'] === null ? null : (string) $row['phone'],
            $row['email'] === null ? null : (string) $row['email'],
            (int) $row['status'],
            Db::parseTime($row['create_time'] === null ? null : (string) $row['create_time'], $zone),
        );
    }

    /**
     * DeptRespVO。
     *
     * @return array{
     *     id: int, name: string, parentId: int, sort: int, leaderUserId: ?int, phone: ?string, email: ?string,
     *     status: int, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'parentId' => $this->parentId,
            'sort' => $this->sort,
            'leaderUserId' => $this->leaderUserId,
            'phone' => $this->phone,
            'email' => $this->email,
            'status' => $this->status,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * DeptSimpleRespVO。
     *
     * @return array{id: int, name: string, parentId: int}
     */
    public function toSimpleRespVO(): array
    {
        return ['id' => $this->id, 'name' => $this->name, 'parentId' => $this->parentId];
    }
}
