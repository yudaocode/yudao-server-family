<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * 登录日志：写入（Java LoginLogServiceImpl#createLoginLog）、分页与详情（LoginLogMapper）。登录流程不在事务里，
 * 日志立即落库，后续失败也保留（与 Java 一致）。
 */
final class LoginLogService
{
    private const string TABLE = 'system_login_log';

    /** LoginResultEnum.SUCCESS。 */
    private const int RESULT_SUCCESS = 0;

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。operator 为当前请求的登录用户
     * （DefaultDBFieldHandler 写 creator、updater），匿名请求为 null（两列写 SQL NULL）。各列原样写入、不截断，超过列宽时写库
     * 失败、按系统异常（Java 9be291b8 双库实跑 60 个字符的 IP，e2e/tests/test_auth_regressions.py
     * UsernameAndAuditTest#test_login_audit_fields_and_ip_width）。
     */
    public function createLoginLog(
        TenantScope $scope,
        int $logType,
        ?int $userId,
        int $userType,
        string $username,
        int $result,
        string $userIp,
        string $userAgent,
        ?int $operator,
    ): void {
        $now = Db::formatTime($this->config->now());
        Db::insert($this->conn, self::TABLE, [
            'log_type' => $logType,
            'trace_id' => '',
            'user_id' => $userId ?? 0,
            'user_type' => $userType,
            'username' => $username,
            'result' => $result,
            'user_ip' => $userIp,
            'user_agent' => $userAgent,
            'create_time' => $now,
            'update_time' => $now,
            'tenant_id' => $scope->insertId(),
        ], $operator);
    }

    /**
     * LoginLogMapper#selectPage：userIp、username 模糊，创建时间区间；status 为 true 只取 result = 0（SUCCESS），
     * false 只取 result > 0，null 不限；按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function getLoginLogPage(TenantScope $tenant, PageParam $page, ?string $userIp, ?string $username, ?bool $status, array $createTime): array
    {
        [$total, $rows] = $page->paginate(function () use ($tenant, $userIp, $username, $status, $createTime): BaseQuery {
            $query = Db::likeIfPresent($this->query($tenant), 'user_ip', $userIp);
            $query = Db::likeIfPresent($query, 'username', $username);
            $query = Db::betweenIfPresent($query, 'create_time', $createTime[0], $createTime[1]);

            return match ($status) {
                true => $query->where('result', '=', self::RESULT_SUCCESS),
                false => $query->where('result', '>', self::RESULT_SUCCESS),
                null => $query,
            };
        }, ['id' => 'desc']);

        return [$total, array_map($this->toRespVO(...), $rows)];
    }

    /**
     * LoginLogController#getLoginLog：selectById，不存在为 null。
     *
     * @return array<string, mixed>|null
     */
    public function getLoginLog(TenantScope $tenant, int $id): ?array
    {
        $row = $this->query($tenant)->where('id', '=', $id)->order('id')->limit(1)->select()->toArray()[0] ?? null;

        return $row === null ? null : $this->toRespVO($row);
    }

    private function query(TenantScope $tenant): BaseQuery
    {
        return Db::notDeleted($tenant->table($this->conn, self::TABLE), self::TABLE);
    }

    /**
     * LoginLogRespVO（字段顺序同 Java 声明）。
     *
     * @param array<string, mixed> $row
     * @return array{
     *     id: int, logType: int, userId: int, userType: int, traceId: string, username: string, result: int,
     *     userIp: string, userAgent: string, createTime: ?\DateTimeImmutable,
     * }
     */
    private function toRespVO(array $row): array
    {
        return [
            'id' => (int) $row['id'],
            'logType' => (int) $row['log_type'],
            'userId' => (int) $row['user_id'],
            'userType' => (int) $row['user_type'],
            'traceId' => (string) $row['trace_id'],
            'username' => (string) $row['username'],
            'result' => (int) $row['result'],
            'userIp' => (string) $row['user_ip'],
            'userAgent' => (string) $row['user_agent'],
            'createTime' => Db::parseTime((string) $row['create_time'], $this->config->zone()),
        ];
    }
}
