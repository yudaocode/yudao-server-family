<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_mail_template（MailTemplateMapper）：表不带租户，查询不带租户条件。
 */
final class MailTemplateRepository
{
    public const string TABLE = 'system_mail_template';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?MailTemplateDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * MailTemplateMapper#selectByCode（selectOne）：多于一行未删除的同编码模板时按系统异常（TooManyResultsException）。
     */
    public function selectByCode(ConnectionInterface $conn, string $code): ?MailTemplateDO
    {
        $rows = $this->rows($this->query($conn)->where('code', '=', $code)->order('id')->limit(2));
        if (count($rows) > 1) {
            throw new \RuntimeException('邮件模板编码 ' . $code . ' 有多行');
        }

        return $rows[0] ?? null;
    }

    public function countByAccountId(ConnectionInterface $conn, int $accountId): int
    {
        return (int) $this->query($conn)->where('account_id', '=', $accountId)->count();
    }

    /**
     * MailTemplateMapper#selectListByStatus（按主键顺序）。
     *
     * @return list<MailTemplateDO>
     */
    public function selectListByStatus(ConnectionInterface $conn, int $status): array
    {
        return $this->rows($this->query($conn)->where('status', '=', $status)->order('id'));
    }

    /**
     * MailTemplateMapper#selectPage：status、accountId 精确，code、name 模糊，创建时间区间，按 id 倒序。
     *
     * @param array{status: ?int, code: ?string, name: ?string, accountId: ?int, createTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<MailTemplateDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, array $filter): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $filter): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn), 'status', $filter['status']);
            $query = Db::likeIfPresent($query, 'code', $filter['code']);
            $query = Db::likeIfPresent($query, 'name', $filter['name']);
            $query = Db::eqIfPresent($query, 'account_id', $filter['accountId']);

            return Db::betweenIfPresent($query, 'create_time', $filter['createTime'][0], $filter['createTime'][1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): MailTemplateDO => MailTemplateDO::fromRow($row, $zone), $rows)];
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
     * @return list<MailTemplateDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): MailTemplateDO => MailTemplateDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
