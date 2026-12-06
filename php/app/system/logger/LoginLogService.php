<?php

declare(strict_types=1);

namespace app\system\logger;

use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use think\db\ConnectionInterface;

/**
 * 登录日志（Java LoginLogServiceImpl#createLoginLog）。登录流程不在事务里，日志立即落库，后续失败也保留（与 Java 一致）。
 */
final class LoginLogService
{
    private const string TABLE = 'system_login_log';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * trace_id 为空串：没有接入链路追踪，与 Java 未挂 SkyWalking 时一致。operator 为当前请求的登录用户
     * （DefaultDBFieldHandler 写 creator、updater），匿名请求为 null（两列取库默认值）。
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
            'username' => mb_substr($username, 0, 50),
            'result' => $result,
            'user_ip' => mb_substr($userIp, 0, 50),
            'user_agent' => mb_substr($userAgent, 0, 512),
            'create_time' => $now,
            'update_time' => $now,
            'tenant_id' => $scope->insertId(),
        ], $operator);
    }
}
