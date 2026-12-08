<?php

declare(strict_types=1);

namespace app\system\sms;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * system_sms_log（SmsLogMapper）：@TenantIgnore，查询不带租户条件。
 */
final class SmsLogRepository
{
    public const string TABLE = 'system_sms_log';

    public function __construct(private readonly YudaoConfig $config) {}

    private function query(ConnectionInterface $conn): BaseQuery
    {
        return Db::notDeleted(Db::table($conn, self::TABLE), self::TABLE);
    }

    public function selectById(ConnectionInterface $conn, int $id): ?SmsLogDO
    {
        return $this->rows($this->query($conn)->where('id', '=', $id)->order('id')->limit(1))[0] ?? null;
    }

    /**
     * SmsLogMapper#selectByApiSerialNo（selectOne），限定渠道编码：多于一行时按系统异常（TooManyResultsException）。
     */
    public function selectIdBySerialNo(ConnectionInterface $conn, string $serialNo, string $channelCode): ?int
    {
        $ids = $this->query($conn)->where('api_serial_no', '=', $serialNo)->where('channel_code', '=', $channelCode)
            ->order('id')->limit(2)->column('id');
        if (count($ids) > 1) {
            throw new \RuntimeException('短信日志流水号 ' . $serialNo . ' 有多行');
        }

        return $ids === [] ? null : (int) $ids[0];
    }

    /**
     * SmsLogMapper#selectPage：channelId、templateId、sendStatus、receiveStatus 精确，mobile 模糊，发送与接收时间区间，
     * 按 id 倒序。
     *
     * @param array{channelId: ?int, templateId: ?int, mobile: ?string, sendStatus: ?int, sendTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}, receiveStatus: ?int, receiveTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<SmsLogDO>}
     */
    public function selectPage(ConnectionInterface $conn, PageParam $page, array $filter): array
    {
        [$total, $rows] = $page->paginate(function () use ($conn, $filter): BaseQuery {
            $query = Db::eqIfPresent($this->query($conn), 'channel_id', $filter['channelId']);
            $query = Db::eqIfPresent($query, 'template_id', $filter['templateId']);
            $query = Db::likeIfPresent($query, 'mobile', $filter['mobile']);
            $query = Db::eqIfPresent($query, 'send_status', $filter['sendStatus']);
            $query = Db::betweenIfPresent($query, 'send_time', $filter['sendTime'][0], $filter['sendTime'][1]);
            $query = Db::eqIfPresent($query, 'receive_status', $filter['receiveStatus']);

            return Db::betweenIfPresent($query, 'receive_time', $filter['receiveTime'][0], $filter['receiveTime'][1]);
        }, ['id' => 'desc']);
        $zone = $this->config->zone();

        return [$total, array_map(static fn(array $row): SmsLogDO => SmsLogDO::fromRow($row, $zone), $rows)];
    }

    /**
     * @param array<string, mixed> $row
     */
    public function insert(ConnectionInterface $conn, array $row, ?int $operator): int
    {
        return Db::insertRow($conn, self::TABLE, $row, $operator, $this->config->now());
    }

    /**
     * 按编号更新（null 字段由调用方去掉）；channelCode 不为 null 时同时限定日志的渠道编码。不写 updater（Java 后台线程、
     * 回调都没有登录用户）。
     *
     * @param array<string, mixed> $values
     */
    public function updateById(ConnectionInterface $conn, int $id, ?string $channelCode, array $values): int
    {
        $query = $this->query($conn)->where('id', '=', $id);
        if ($channelCode !== null) {
            $query = $query->where('channel_code', '=', $channelCode);
        }

        return Db::updateRow($query, $values, null, $this->config->now());
    }

    /**
     * @return list<SmsLogDO>
     */
    private function rows(BaseQuery $query): array
    {
        $zone = $this->config->zone();

        return array_values(array_map(static fn(array $row): SmsLogDO => SmsLogDO::fromRow($row, $zone), $query->select()->toArray()));
    }
}
