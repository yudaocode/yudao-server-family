<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use app\framework\web\Validation;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_mail_log（MailLogMapper）：表不带租户，查询不带租户条件。
 */
final class MailLogRepository
{
    public const string TABLE = 'system_mail_log';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?MailLogDO
    {
        $zone = $this->config->zone();
        $rows = $this->query($conn)->where('id', '=', $id)->order('id')->limit(1)->select()->toArray();

        return $rows === [] ? null : MailLogDO::fromRow($rows[0], $zone);
    }

    /**
     * MailLogMapper#selectPage：userId、userType、accountId、templateId、sendStatus 精确，发送时间区间；toMail 按 Hutool
     * StrUtil.isNotBlank（NBSP、U+3000、U+FEFF 等也算空白）非空白时按 MyBatisUtils.findInSet 精确匹配（值不去空白），按 id 倒序。
     *
     * @param array{userId: ?int, userType: ?int, toMail: ?string, accountId: ?int, templateId: ?int, sendStatus: ?int, sendTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<MailLogDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, array $filter): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $filter): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn), 'user_id', $filter['userId']);
            $query = Db::eqIfPresent($query, 'user_type', $filter['userType']);
            $query = Db::eqIfPresent($query, 'account_id', $filter['accountId']);
            $query = Db::eqIfPresent($query, 'template_id', $filter['templateId']);
            $query = Db::eqIfPresent($query, 'send_status', $filter['sendStatus']);
            $query = Db::betweenIfPresent($query, 'send_time', $filter['sendTime'][0], $filter['sendTime'][1]);
            if ($filter['toMail'] !== null && !Validation::isHutoolBlank($filter['toMail'])) {
                $query = $query->whereRaw('FIND_IN_SET(?, to_mails) > 0', [$filter['toMail']]);
            }

            return $query;
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): MailLogDO => MailLogDO::fromRow($row, $zone), $rows)];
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
}
