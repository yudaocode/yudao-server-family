<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_notify_template（NotifyTemplateMapper）：NotifyTemplateDO 标注 @TenantIgnore，所有租户共用，查询不带租户条件。
 */
final class NotifyTemplateRepository
{
    public const string TABLE = 'system_notify_template';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?NotifyTemplateDO
    {
        $rows = $this->rows($this->query($conn)->where('id', '=', $id)->limit(1));

        return $rows[0] ?? null;
    }

    /**
     * 管理侧查重取第一行（同 Go）。
     */
    public function selectFirstByCode(ConnectionInterface $conn, string $code): ?NotifyTemplateDO
    {
        $rows = $this->rows($this->query($conn)->where('code', '=', $code)->order('id')->limit(1));

        return $rows[0] ?? null;
    }

    /**
     * NotifyTemplateMapper#selectByCode（selectOne）：多于一行未删除的同编码模板时按系统异常（TooManyResultsException）。
     */
    public function selectByCode(ConnectionInterface $conn, string $code): ?NotifyTemplateDO
    {
        $rows = $this->rows($this->query($conn)->where('code', '=', $code)->order('id')->limit(2));
        if (count($rows) > 1) {
            throw new \RuntimeException('有多个未删除的站内信模板编码相同');
        }

        return $rows[0] ?? null;
    }

    /**
     * NotifyTemplateMapper#selectListByStatus（按主键顺序）。
     *
     * @return list<NotifyTemplateDO>
     */
    public function selectListByStatus(ConnectionInterface $conn, int $status): array
    {
        return $this->rows($this->query($conn)->where('status', '=', $status)->order('id'));
    }

    /**
     * NotifyTemplateMapper#selectPage：code、name 模糊，status 精确，创建时间区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyTemplateDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $code, ?string $name, ?int $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $code, $name, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'code', $code);
            $query = Db::likeIfPresent($query, 'name', $name);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): NotifyTemplateDO => NotifyTemplateDO::fromRow($row, $zone), $rows)];
    }

    /**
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
     * @return list<NotifyTemplateDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): NotifyTemplateDO => NotifyTemplateDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
