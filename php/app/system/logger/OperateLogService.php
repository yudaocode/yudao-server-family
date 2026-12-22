<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\operatelog\OperateLogRequest;
use app\framework\operatelog\OperateLogWriter;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 操作日志：写入（OperateLogWriter）、分页与详情，对应 Java OperateLogServiceImpl、OperateLogMapper。
 *
 * 与 Java 的差异：Java 由 mzt-biz-log 在方法返回后异步写入，这里由最外层 Service 在事务提交成功后同步写入（失败只记
 * 日志，同 Go）；trace_id 为空串（未接入链路追踪）；creator、updater 取列默认值（Java 异步线程取不到登录用户）。
 */
final class OperateLogService implements OperateLogWriter
{
    private const string TABLE = 'system_operate_log';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {}

    public function createOperateLogs(int $tenantId, OperateLogRequest $request, array $records): void
    {
        foreach ($records as $record) {
            Db::insertRow($this->conn, self::TABLE, [
                'trace_id' => '',
                'user_id' => $request->userId,
                'user_type' => $request->userType,
                'type' => $record->type,
                'sub_type' => $record->subType,
                'biz_id' => $record->bizId,
                'action' => mb_substr($record->action, 0, 2000),
                'extra' => mb_substr($record->extra, 0, 2000),
                'request_method' => $request->method,
                'request_url' => mb_substr($request->url, 0, 255),
                'user_ip' => mb_substr($request->userIp, 0, 50),
                'user_agent' => mb_substr($request->userAgent, 0, 512),
                'tenant_id' => $tenantId,
            ], null, $this->config->now());
        }
    }

    /**
     * OperateLogMapper#selectPage：userId、bizId 精确，type、subType、action 模糊，创建时间区间，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function getOperateLogPage(TenantScope $tenant, PageParam $page, ?int $userId, ?int $bizId, ?string $type, ?string $subType, ?string $action, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($tenant, $userId, $bizId, $type, $subType, $action, $createTime): BaseQuery {
            $query = Db::eqIfPresent($this->query($tenant), 'user_id', $userId);
            $query = Db::eqIfPresent($query, 'biz_id', $bizId);
            $query = Db::likeIfPresent($query, 'type', $type);
            $query = Db::likeIfPresent($query, 'sub_type', $subType);
            $query = Db::likeIfPresent($query, 'action', $action);

            return Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);
        }, ['id' => 'desc']);
        $names = $this->nicknames($tenant, array_values(array_unique(array_map(static fn(array $row): int => (int) $row['user_id'], $rows))));

        return [$total, array_map(fn(array $row): array => $this->toRespVO($row, $names[(int) $row['user_id']] ?? null), $rows)];
    }

    /**
     * OperateLogController#getOperateLog（没有 @TransMethodResult，userName 为 null）。
     *
     * @return array<string, mixed>|null
     */
    public function getOperateLog(TenantScope $tenant, int $id): ?array
    {
        $row = $this->query($tenant)->where('id', '=', $id)->order('id')->limit(1)->select()->toArray()[0] ?? null;

        return $row === null ? null : $this->toRespVO($row, null);
    }

    private function query(TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($this->conn, self::TABLE), self::TABLE);
    }

    /**
     * easy-trans 翻译 userId → AdminUserDO.nickname：按租户查，不套数据权限（Java 翻译时数据权限不生效）。
     *
     * @param list<int> $ids
     * @return array<int, string>
     */
    private function nicknames(TenantScope $tenant, array $ids): array
    {
        if ($ids === []) {
            return [];
        }
        $rows = Db::notDeleted($tenant->table($this->conn, 'system_users'), 'system_users')
            ->whereIn('id', $ids)->field('id, nickname')->select()->toArray();
        $result = [];
        foreach ($rows as $row) {
            $result[(int) $row['id']] = (string) $row['nickname'];
        }

        return $result;
    }

    /**
     * OperateLogRespVO。
     *
     * @param array<string, mixed> $row
     * @return array{
     *     id: int, traceId: string, userId: int, userName: ?string, userType: int, type: string, subType: string,
     *     bizId: int, action: string, extra: string, requestMethod: ?string, requestUrl: ?string, userIp: ?string,
     *     userAgent: ?string, createTime: ?\DateTimeImmutable,
     * }
     */
    private function toRespVO(array $row, ?string $userName): array
    {
        $text = static fn(mixed $value): ?string => $value === null ? null : (string) $value;

        return [
            'id' => (int) $row['id'],
            'traceId' => (string) $row['trace_id'],
            'userId' => (int) $row['user_id'],
            'userName' => $userName,
            'userType' => (int) $row['user_type'],
            'type' => (string) $row['type'],
            'subType' => (string) $row['sub_type'],
            'bizId' => (int) $row['biz_id'],
            'action' => (string) $row['action'],
            'extra' => (string) $row['extra'],
            'requestMethod' => $text($row['request_method']),
            'requestUrl' => $text($row['request_url']),
            'userIp' => $text($row['user_ip']),
            'userAgent' => $text($row['user_agent']),
            'createTime' => Db::parseTime($text($row['create_time']), $this->config->zone()),
        ];
    }
}
