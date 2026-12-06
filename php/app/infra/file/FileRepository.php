<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * infra_file 的查询与写入（FileMapper）。FileDO 是 @TenantIgnore 的实体，不按租户过滤。
 */
final class FileRepository
{
    public const string TABLE = 'infra_file';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?FileDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->limit(1))[0] ?? null;
    }

    /**
     * FileMapper#selectByConfigIdAndPath：同一路径有多条记录时取编号最大的一条。
     */
    public function selectLatestByConfigIdAndPath(ConnectionInterface $conn, int $configId, string $path): ?FileDO
    {
        return $this->rows($this->query($conn)->where('config_id', '=', $configId)->where('path', '=', $path)
            ->order('id', 'desc')->limit(1))[0] ?? null;
    }

    /**
     * 插入一行（值为 null 的列不写），返回编号。
     *
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * BaseMapper#selectByIds：按编号顺序返回。
     *
     * @param list<int> $ids
     * @return list<FileDO>
     */
    public function selectByIds(ConnectionInterface $conn, array $ids): array
    {
        return $this->rows($this->query($conn)->whereIn('id', $ids)->order('id'));
    }

    /**
     * FileMapper#selectPage：path、type 模糊，create_time 区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<FileDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $path, ?string $type, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $path, $type, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'path', $path);
            $query = Db::likeIfPresent($query, 'type', $type);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): FileDO => FileDO::fromRow($row, $zone), $rows)];
    }

    /**
     * FileMapper#deleteById、deleteByIds：逻辑删除并补 updater、update_time（MyBatis-Plus 3.5.18.1，见 Db::markDeletedBy）。
     *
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
     * @return list<FileDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): FileDO => FileDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
