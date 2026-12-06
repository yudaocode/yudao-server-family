<?php

declare(strict_types=1);

namespace app\infra\config;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * infra_config 的查询与写入（ConfigMapper）。ConfigDO 是 @TenantIgnore 的实体（没有 tenant_id 列），不按租户过滤。
 */
final class ConfigRepository
{
    public const string TABLE = 'infra_config';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?ConfigDO
    {
        $row = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1)->find();

        return $row === null ? null : ConfigDO::fromRow($row, $this->config->zone());
    }

    /**
     * 按 key 取出的行（最多 limit 行，按主键升序）：管理侧查重取第一行，读取接口按 selectOne 判断多行。
     *
     * @return list<ConfigDO>
     */
    public function selectListByKey(ConnectionInterface $conn, string $key, int $limit): array
    {
        return $this->rows($this->query($conn)->where('config_key', '=', $key)->order('id')->limit($limit));
    }

    /**
     * @param list<int> $ids
     * @return list<ConfigDO>
     */
    public function selectByIds(ConnectionInterface $conn, array $ids): array
    {
        return $this->rows($this->query($conn)->whereIn('id', $ids)->order('id'));
    }

    /**
     * ConfigMapper#selectPage：name、config_key 模糊，type 精确，create_time 区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<ConfigDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $name, ?string $key, ?int $type, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $key, $type, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'name', $name);
            $query = Db::likeIfPresent($query, 'config_key', $key);
            $query = Db::eqIfPresent($query, 'type', $type);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): ConfigDO => ConfigDO::fromRow($row, $zone), $rows)];
    }

    /**
     * 写入一行。请求里带 id 时照写（ConfigConvert 同名映射），显式编号与自增的返回规则见 Db::insertRow。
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
     * @return list<ConfigDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): ConfigDO => ConfigDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
