<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\db\Db;
use app\framework\db\JsonLongSet;

/**
 * system_users 的一行（Java AdminUserDO）。post_ids 是 JacksonTypeHandler 的 `Set<Long>` 列，空白读成 null。
 */
final readonly class AdminUserDO
{
    /**
     * @param list<int>|null $postIds
     */
    public function __construct(
        public int $id,
        public string $username,
        public string $password,
        public string $nickname,
        public ?string $avatar,
        public ?int $deptId,
        public ?string $email,
        public int $status,
        public int $tenantId,
        public ?string $remark = null,
        public ?array $postIds = null,
        public ?string $mobile = null,
        public ?int $sex = null,
        public ?string $loginIp = null,
        public ?\DateTimeImmutable $loginDate = null,
        public ?\DateTimeImmutable $createTime = null,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        return new self(
            (int) $row['id'],
            (string) $row['username'],
            (string) $row['password'],
            (string) $row['nickname'],
            isset($row['avatar']) ? (string) $row['avatar'] : null,
            isset($row['dept_id']) ? (int) $row['dept_id'] : null,
            isset($row['email']) ? (string) $row['email'] : null,
            (int) $row['status'],
            (int) $row['tenant_id'],
            isset($row['remark']) ? (string) $row['remark'] : null,
            JsonLongSet::decode(isset($row['post_ids']) ? (string) $row['post_ids'] : null),
            isset($row['mobile']) ? (string) $row['mobile'] : null,
            isset($row['sex']) ? (int) $row['sex'] : null,
            isset($row['login_ip']) ? (string) $row['login_ip'] : null,
            Db::parseTime(isset($row['login_date']) ? (string) $row['login_date'] : null, $zone),
            Db::parseTime(isset($row['create_time']) ? (string) $row['create_time'] : null, $zone),
        );
    }

    /**
     * UserConvert#convert(user, dept)：UserRespVO。
     *
     * @param array<int, string> $deptNames 部门编号 → 名称（查不到的部门没有名称）
     * @return array{
     *     id: int, username: string, nickname: string, remark: ?string, deptId: ?int, deptName: ?string,
     *     postIds: list<int>|null, email: ?string, mobile: ?string, sex: ?int, avatar: ?string, status: int,
     *     loginIp: ?string, loginDate: ?\DateTimeImmutable, createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(array $deptNames): array
    {
        return [
            'id' => $this->id,
            'username' => $this->username,
            'nickname' => $this->nickname,
            'remark' => $this->remark,
            'deptId' => $this->deptId,
            'deptName' => $this->deptId === null ? null : ($deptNames[$this->deptId] ?? null),
            'postIds' => $this->postIds,
            'email' => $this->email,
            'mobile' => $this->mobile,
            'sex' => $this->sex,
            'avatar' => $this->avatar,
            'status' => $this->status,
            'loginIp' => $this->loginIp,
            'loginDate' => $this->loginDate,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * UserConvert#convertSimpleList 的单个元素：UserSimpleRespVO。
     *
     * @param array<int, string> $deptNames
     * @return array{id: int, nickname: string, avatar: ?string, sex: ?int, deptId: ?int, deptName: ?string}
     */
    public function toSimpleRespVO(array $deptNames): array
    {
        return [
            'id' => $this->id,
            'nickname' => $this->nickname,
            'avatar' => $this->avatar,
            'sex' => $this->sex,
            'deptId' => $this->deptId,
            'deptName' => $this->deptId === null ? null : ($deptNames[$this->deptId] ?? null),
        ];
    }
}
