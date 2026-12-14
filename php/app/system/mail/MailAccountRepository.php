<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_mail_account（MailAccountMapper）：表不带租户，查询不带租户条件。
 */
final class MailAccountRepository
{
    public const string TABLE = 'system_mail_account';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?MailAccountDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * selectList（按主键顺序）。
     *
     * @return list<MailAccountDO>
     */
    public function selectList(ConnectionInterface $conn): array
    {
        return $this->rows($this->query($conn)->order('id'));
    }

    /**
     * MailAccountMapper#selectPage：mail、username 模糊，按 id 倒序。
     *
     * @param array{mail: ?string, username: ?string} $filter
     * @return array{0: int, 1: list<MailAccountDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, array $filter): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $filter): BaseQuery {
            $query = Db::likeIfPresent($this->query($conn), 'mail', $filter['mail']);

            return Db::likeIfPresent($query, 'username', $filter['username']);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): MailAccountDO => MailAccountDO::fromRow($row, $zone), $rows)];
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
     * @return list<MailAccountDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): MailAccountDO => MailAccountDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
