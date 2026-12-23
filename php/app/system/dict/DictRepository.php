<?php

declare(strict_types=1);

namespace app\system\dict;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_dict_type、system_dict_data 的查询与写入（DictTypeMapper、DictDataMapper）。两张表都是 @TenantIgnore 的实体
 * （没有 tenant_id 列），不按租户过滤。
 */
final class DictRepository
{
    public const string TYPE = 'system_dict_type';
    public const string DATA = 'system_dict_data';

    public function __construct(private readonly YudaoConfig $config) {}

    private function typeQuery(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TYPE), self::TYPE);
    }

    private function dataQuery(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::DATA), self::DATA);
    }

    // ---------- 字典类型 ----------

    public function selectTypeById(ConnectionInterface $conn, int $id): ?DictTypeDO
    {
        return $this->firstType($this->typeQuery($conn)->where('id', '=', $id));
    }

    public function selectTypeByType(ConnectionInterface $conn, string $type): ?DictTypeDO
    {
        return $this->firstType($this->typeQuery($conn)->where('type', '=', $type));
    }

    public function selectTypeByName(ConnectionInterface $conn, string $name): ?DictTypeDO
    {
        return $this->firstType($this->typeQuery($conn)->where('name', '=', $name));
    }

    /**
     * @param list<int> $ids
     * @return list<DictTypeDO>
     */
    public function selectTypesByIds(ConnectionInterface $conn, array $ids): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): DictTypeDO => DictTypeDO::fromRow($row, $zone),
            $this->typeQuery($conn)->whereIn('id', $ids)->order('id')->select()->toArray(),
        ));
    }

    /**
     * @return list<DictTypeDO>
     */
    public function selectTypeList(ConnectionInterface $conn): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): DictTypeDO => DictTypeDO::fromRow($row, $zone),
            $this->typeQuery($conn)->order('id')->select()->toArray(),
        ));
    }

    /**
     * DictTypeMapper#selectPage：name、type 模糊，status 精确，create_time 区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<DictTypeDO>}
     */
    public function selectTypePage(ConnectionInterface $conn, PageParam $page, ?string $name, ?string $type, ?int $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $name, $type, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->typeQuery($conn), 'name', $name);
            $query = Db::likeIfPresent($query, 'type', $type);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): DictTypeDO => DictTypeDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insertType(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TYPE, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateTypeById(ConnectionInterface $conn, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->typeQuery($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * DictTypeMapper#updateToDelete 的原生 SQL：`UPDATE system_dict_type SET deleted = 1, deleted_time = ? WHERE id = ?`，
     * 不带逻辑删除条件，也不填 updater（唯一索引含 deleted_time，删除后同类型可以再建）。
     */
    public function updateTypeToDelete(ConnectionInterface $conn, int $id, \DateTimeInterface $deletedTime): void
    {
        Db::table($conn, self::TYPE)->where('id', '=', $id)->update(['deleted' => 1, 'deleted_time' => Db::formatTime($deletedTime)]);
    }

    // ---------- 字典数据 ----------

    public function selectDataById(ConnectionInterface $conn, int $id): ?DictDataDO
    {
        return $this->firstData($this->dataQuery($conn)->where('id', '=', $id));
    }

    public function selectDataByDictTypeAndValue(ConnectionInterface $conn, string $dictType, string $value): ?DictDataDO
    {
        return $this->firstData($this->dataQuery($conn)->where('dict_type', '=', $dictType)->where('value', '=', $value));
    }

    public function selectDataCountByDictType(ConnectionInterface $conn, string $dictType): int
    {
        return (int) $this->dataQuery($conn)->where('dict_type', '=', $dictType)->count();
    }

    /**
     * DictDataMapper#selectListByStatusAndDictType：按主键取出，由 Service 排序。
     *
     * @return list<DictDataDO>
     */
    public function selectDataList(ConnectionInterface $conn, ?int $status, ?string $dictType): array
    {
        $query = Db::eqIfPresent($this->dataQuery($conn), 'status', $status);
        $zone = $this->config->zone();

        return array_values(array_map(
            static fn(array $row): DictDataDO => DictDataDO::fromRow($row, $zone),
            Db::eqIfPresent($query, 'dict_type', $dictType)->order('id')->select()->toArray(),
        ));
    }

    /**
     * DictDataMapper#selectPage：label 模糊，dict_type、status 精确，按 dict_type、sort 倒序。
     *
     * @return array{0: int, 1: list<DictDataDO>}
     */
    public function selectDataPage(ConnectionInterface $conn, PageParam $page, ?string $label, ?string $dictType, ?int $status): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $label, $dictType, $status): BaseQuery {
            $query = Db::likeIfPresent($this->dataQuery($conn), 'label', $label);
            $query = Db::eqIfPresent($query, 'dict_type', $dictType);

            return Db::eqIfPresent($query, 'status', $status);
        }, ['dict_type' => 'desc', 'sort' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): DictDataDO => DictDataDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insertData(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::DATA, $row, $operator, $this->config->now());
    }

    /**
     * @param array<string, mixed> $values
     */
    public function updateDataById(ConnectionInterface $conn, int $id, array $values, ?int $operator): int
    {
        return Db::updateRow($this->dataQuery($conn)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    /**
     * @param list<int> $ids
     */
    public function deleteDataByIds(ConnectionInterface $conn, array $ids, ?int $operator): int
    {
        if ($ids === []) {
            return 0;
        }

        return Db::markDeletedBy($this->dataQuery($conn)->whereIn('id', $ids), self::DATA, $operator, $this->config->now());
    }

    private function firstType(BaseQuery $query): ?DictTypeDO
    {
        $row = Db::one($query->limit(2)->select()->toArray());

        return $row === null ? null : DictTypeDO::fromRow($row, $this->config->zone());
    }

    private function firstData(BaseQuery $query): ?DictDataDO
    {
        $row = Db::one($query->limit(2)->select()->toArray());

        return $row === null ? null : DictDataDO::fromRow($row, $this->config->zone());
    }
}
