<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_sms_channel（SmsChannelMapper）：@TenantIgnore，查询不带租户条件。
 */
final class SmsChannelRepository
{
    public const string TABLE = 'system_sms_channel';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?SmsChannelDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * 全部渠道（含关闭的），按编号排序。
     *
     * @return list<SmsChannelDO>
     */
    public function selectList(ConnectionInterface $conn): array
    {
        return $this->rows($this->query($conn)->order('id'));
    }

    /**
     * SmsChannelMapper#selectPage：signature 模糊、status 精确、创建时间区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<SmsChannelDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, ?string $signature, ?int $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $signature, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'signature', $signature);
            $query = Db::eqIfPresent($query, 'status', $status);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): SmsChannelDO => SmsChannelDO::fromRow($row, $zone), $rows)];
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
     * @return list<SmsChannelDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): SmsChannelDO => SmsChannelDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
