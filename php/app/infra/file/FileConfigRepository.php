<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * infra_file_config 的查询与写入（FileConfigMapper）。FileConfigDO 是 @TenantIgnore 的实体，不按租户过滤。
 */
final class FileConfigRepository
{
    public const string TABLE = 'infra_file_config';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?FileConfigDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * 已逻辑删除的行，只供 FileConfigService::getFileClient 判断本实例是否构造过它的客户端。
     */
    public function selectDeletedById(ConnectionInterface $conn, int $id): ?FileConfigDO
    {
        return $this->rows(Db::table($conn, self::TABLE)->where('id', '=', $id)->where('deleted', '=', 1)->limit(1))[0] ?? null;
    }

    /**
     * @param list<int> $ids
     * @return list<FileConfigDO>
     */
    public function selectByIds(ConnectionInterface $conn, array $ids): array
    {
        return $this->rows($this->query($conn)->whereIn('id', $ids)->order('id'));
    }

    /**
     * FileConfigMapper#selectByMaster 的前两行（按编号）：调用方据此区分没有、恰好一个与多个主配置。
     *
     * @return list<FileConfigDO>
     */
    public function selectMasters(ConnectionInterface $conn): array
    {
        return $this->rows($this->query($conn)->where('master', '=', 1)->order('id')->limit(2));
    }

    /**
     * 在调用方事务里按编号顺序锁住全部未删除的配置行（FOR UPDATE），返回编号 → 是否主配置。
     *
     * @return array<int, bool>
     */
    public function lockAll(ConnectionInterface $conn): array
    {
        $locked = [];
        foreach ($this->query($conn)->field('id, master')->order('id')->lock(true)->select()->toArray() as $row) {
            $locked[(int) $row['id']] = Db::bit($row['master']);
        }

        return $locked;
    }

    /**
     * FileConfigMapper#selectPage：name 模糊、storage 精确、create_time 区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<FileConfigDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $name, ?int $storage, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $storage, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'name', $name);
            $query = Db::eqIfPresent($query, 'storage', $storage);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): FileConfigDO => FileConfigDO::fromRow($row, $zone), $rows)];
    }

    /**
     * 写入一行。请求里带 id 时照写（FileConfigConvert 同名映射），显式编号与自增的返回规则见 Db::insertRow。
     *
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * FileConfigMapper#updateBatch（无条件）：更新全部未删除的行。
     *
     * @param array<string, mixed> $values
     */
    public function updateAll(ConnectionInterface $conn, array $values, ?int $operator): int
    {
        return Db::updateRow($this->query($conn), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteByIds(ConnectionInterface $conn, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->query($conn)->whereIn('id', $ids), self::TABLE, $operator, $this->config->now());
    }

    /**
     * @return list<FileConfigDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): FileConfigDO => FileConfigDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
