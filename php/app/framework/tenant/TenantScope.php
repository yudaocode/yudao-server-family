<?php

declare(strict_types=1);

namespace app\framework\tenant;

use app\framework\db\Db;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 访问带 tenant_id 的表时的租户作用域，对应 Java TenantContextHolder + TenantDatabaseInterceptor。
 *
 * Repository 方法必须接收它，用 table() 取已经加好租户条件的查询；忽略租户只能显式 ignore(原因)。
 * 不放进静态属性：每次请求、每个常驻进程任务显式传入（php/AGENTS.md 第 5、6 节）。
 */
final readonly class TenantScope
{
    private function __construct(
        private ?int $id,
        private string $reason,
    ) {}

    public static function of(int $id): self
    {
        return new self($id, '');
    }

    /**
     * 忽略租户（Java @TenantIgnore / TenantUtils.executeIgnore），reason 写明依据。
     */
    public static function ignore(string $reason): self
    {
        return new self(null, $reason);
    }

    public function isIgnore(): bool
    {
        return $this->id === null;
    }

    /**
     * 租户编号；忽略租户时为 null。
     */
    public function id(): ?int
    {
        return $this->id;
    }

    /**
     * 指定表的查询，按租户过滤时已加上 `表.tenant_id = ?`。
     */
    public function table(ConnectionInterface $conn, string $table): BaseQuery
    {
        return $this->where(Db::table($conn, $table), $table);
    }

    /**
     * 给已有查询追加某张表的租户条件（联表时每张带租户的表都要加）。
     */
    public function where(BaseQuery $query, string $table): BaseQuery
    {
        return $this->id === null ? $query : $query->where($table . '.tenant_id', '=', $this->id);
    }

    /**
     * 插入带租户的表时写入的租户编号；忽略租户的作用域不能写带租户的表（Java 此时 NPE）。
     */
    public function insertId(): int
    {
        if ($this->id === null) {
            throw new \LogicException('忽略租户（' . $this->reason . '）时不能写入带租户的表');
        }

        return $this->id;
    }

    public function __toString(): string
    {
        return $this->id === null ? 'ignore(' . $this->reason . ')' : 'tenant(' . $this->id . ')';
    }
}
