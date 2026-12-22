<?php

declare(strict_types=1);

namespace app\infra\logger;

use app\framework\apilog\ApiAccessLogRecord;
use app\framework\apilog\ApiErrorLogRecord;
use app\framework\apilog\ApiLogWriter;
use app\framework\apilog\StringUtils;
use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\infra\enums\ApiErrorLogProcessStatus;
use app\infra\enums\ErrorCode;
use think\db\BaseQuery;
use think\db\ConnectionInterface;

/**
 * API 访问日志与错误日志：写入（ApiLogWriter）、分页、详情与错误日志的处理状态，对应 Java ApiAccessLogServiceImpl、
 * ApiErrorLogServiceImpl 与两个 Mapper。两张表的实体继承 BaseDO、没有 @TenantIgnore：读写都按租户。
 *
 * 写入：request_params 截到 8000、result_msg 截到 512（StrUtils.maxLength，按 UTF-16 码元，超出时以 `...` 结尾），
 * 其它列不截断（超出列宽时 MySQL 严格模式拒绝、这条丢失，与 Java 一致）；trace_id 为空串（未接入链路追踪）；
 * application_name 固定 yudao-server。访问日志的 creator、updater 为 SQL NULL（Java 在 Spring Security 外层写入，登录用户已清空，填充字段照样进 INSERT），
 * 错误日志写发生异常时的登录用户。时间列带微秒写入，由 MySQL 按 datetime(0) 四舍五入（同 Java 的 LocalDateTime）。
 */
final class ApiLogService implements ApiLogWriter
{
    public const string ACCESS_TABLE = 'infra_api_access_log';

    public const string ERROR_TABLE = 'infra_api_error_log';

    public const string APPLICATION_NAME = 'yudao-server';

    private const int REQUEST_PARAMS_MAX_LENGTH = 8000;

    private const int RESULT_MSG_MAX_LENGTH = 512;

    private const string MICRO_FORMAT = 'Y-m-d H:i:s.u';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly YudaoConfig $config,
    ) {}

    /**
     * ApiAccessLogServiceImpl#cleanAccessLog：物理删除 create_time 早于 exceedDay 天前的访问日志（忽略租户）。
     */
    public function cleanAccessLog(int $exceedDay, int $deleteLimit): int
    {
        return Db::cleanBefore($this->conn, self::ACCESS_TABLE, 'create_time', $this->config->now(), $exceedDay, $deleteLimit);
    }

    /**
     * ApiErrorLogServiceImpl#cleanErrorLog：物理删除 create_time 早于 exceedDay 天前的错误日志（忽略租户）。
     */
    public function cleanErrorLog(int $exceedDay, int $deleteLimit): int
    {
        return Db::cleanBefore($this->conn, self::ERROR_TABLE, 'create_time', $this->config->now(), $exceedDay, $deleteLimit);
    }

    public function createApiAccessLog(ApiAccessLogRecord $log): void
    {
        Db::insertRow($this->conn, self::ACCESS_TABLE, [
            'trace_id' => '',
            'user_id' => $log->userId,
            'user_type' => $log->userType,
            'application_name' => self::APPLICATION_NAME,
            'request_method' => $log->requestMethod,
            'request_url' => $log->requestUrl,
            'request_params' => $log->requestParams === null ? null : StringUtils::maxLength($log->requestParams, self::REQUEST_PARAMS_MAX_LENGTH),
            'user_ip' => $log->userIp,
            'user_agent' => $log->userAgent,
            'operate_module' => $log->operateModule,
            'operate_name' => $log->operateName,
            'operate_type' => $log->operateType,
            'begin_time' => $this->time($log->beginTime),
            'end_time' => $this->time($log->endTime),
            'duration' => $log->duration,
            'result_code' => $log->resultCode,
            'result_msg' => StringUtils::maxLength($log->resultMsg, self::RESULT_MSG_MAX_LENGTH),
            'tenant_id' => $log->tenantId,
        ], null, $this->config->now());
    }

    public function createApiErrorLog(ApiErrorLogRecord $log): void
    {
        $exception = $log->exception;
        Db::insertRow($this->conn, self::ERROR_TABLE, [
            'trace_id' => '',
            'user_id' => $log->userId,
            'user_type' => $log->userType,
            'application_name' => self::APPLICATION_NAME,
            'request_method' => $log->requestMethod,
            'request_url' => $log->requestUrl,
            'request_params' => StringUtils::maxLength($log->requestParams, self::REQUEST_PARAMS_MAX_LENGTH),
            'user_ip' => $log->userIp,
            'user_agent' => $log->userAgent,
            'exception_time' => $this->time($log->exceptionTime),
            'exception_name' => $exception->name,
            'exception_message' => $exception->message,
            'exception_root_cause_message' => $exception->rootCauseMessage,
            'exception_stack_trace' => $exception->stackTrace,
            'exception_class_name' => $exception->className,
            'exception_file_name' => $exception->fileName,
            'exception_method_name' => $exception->methodName,
            'exception_line_number' => $exception->lineNumber,
            'process_status' => ApiErrorLogProcessStatus::INIT,
            'tenant_id' => $log->tenantId,
        ], $log->operator, $this->config->now());
    }

    /**
     * ApiAccessLogMapper#selectPage：userId、userType、applicationName 精确，requestUrl 模糊，beginTime 区间，
     * duration 大于等于，resultCode 精确，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $beginTime
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function getApiAccessLogPage(
        TenantScope $tenant,
        PageParam $page,
        ?int $userId,
        ?int $userType,
        ?string $applicationName,
        ?string $requestUrl,
        array $beginTime,
        ?int $duration,
        ?int $resultCode,
    ): array {
        [$total, $rows] = $page->paginate(function () use ($tenant, $userId, $userType, $applicationName, $requestUrl, $beginTime, $duration, $resultCode): BaseQuery {
            $query = Db::eqIfPresent($this->query($tenant, self::ACCESS_TABLE), 'user_id', $userId);
            $query = Db::eqIfPresent($query, 'user_type', $userType);
            $query = Db::eqIfPresent($query, 'application_name', $applicationName);
            $query = Db::likeIfPresent($query, 'request_url', $requestUrl);
            $query = Db::betweenIfPresent($query, 'begin_time', $beginTime[0], $beginTime[1]);
            if ($duration !== null) {
                $query = $query->where('duration', '>=', $duration);
            }

            return Db::eqIfPresent($query, 'result_code', $resultCode);
        }, ['id' => 'desc']);

        return [$total, array_map($this->accessRespVO(...), $rows)];
    }

    /**
     * @return array<string, mixed>|null
     */
    public function getApiAccessLog(TenantScope $tenant, int $id): ?array
    {
        $row = $this->findById($tenant, self::ACCESS_TABLE, $id);

        return $row === null ? null : $this->accessRespVO($row);
    }

    /**
     * ApiErrorLogMapper#selectPage：userId、userType、applicationName 精确，requestUrl 模糊，exceptionTime 区间，
     * processStatus 精确，按 id 倒序。
     *
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $exceptionTime
     * @return array{0: int, 1: list<array<string, mixed>>}
     */
    public function getApiErrorLogPage(
        TenantScope $tenant,
        PageParam $page,
        ?int $userId,
        ?int $userType,
        ?string $applicationName,
        ?string $requestUrl,
        array $exceptionTime,
        ?int $processStatus,
    ): array {
        [$total, $rows] = $page->paginate(function () use ($tenant, $userId, $userType, $applicationName, $requestUrl, $exceptionTime, $processStatus): BaseQuery {
            $query = Db::eqIfPresent($this->query($tenant, self::ERROR_TABLE), 'user_id', $userId);
            $query = Db::eqIfPresent($query, 'user_type', $userType);
            $query = Db::eqIfPresent($query, 'application_name', $applicationName);
            $query = Db::likeIfPresent($query, 'request_url', $requestUrl);
            $query = Db::betweenIfPresent($query, 'exception_time', $exceptionTime[0], $exceptionTime[1]);

            return Db::eqIfPresent($query, 'process_status', $processStatus);
        }, ['id' => 'desc']);

        return [$total, array_map($this->errorRespVO(...), $rows)];
    }

    /**
     * @return array<string, mixed>|null
     */
    public function getApiErrorLog(TenantScope $tenant, int $id): ?array
    {
        $row = $this->findById($tenant, self::ERROR_TABLE, $id);

        return $row === null ? null : $this->errorRespVO($row);
    }

    /**
     * ApiErrorLogServiceImpl#updateApiErrorLogProcess：只有未处理的日志能标记，处理状态的取值不校验；与 Java 一样先查
     * 再按编号更新，不加锁。processUserId 是当前登录用户（为 null 时不写该列）。
     */
    public function updateApiErrorLogProcess(TenantScope $tenant, int $id, int $processStatus, ?int $operator): void
    {
        $row = $this->findById($tenant, self::ERROR_TABLE, $id);
        if ($row === null) {
            throw ServiceException::of(ErrorCode::apiErrorLogNotFound());
        }
        if ((int) $row['process_status'] !== ApiErrorLogProcessStatus::INIT) {
            throw ServiceException::of(ErrorCode::apiErrorLogProcessed());
        }
        $values = ['process_status' => $processStatus, 'process_time' => $this->time($this->config->now())];
        if ($operator !== null) {
            $values['process_user_id'] = $operator;
        }
        Db::updateRow($this->query($tenant, self::ERROR_TABLE)->where('id', '=', $id), $values, $operator, $this->config->now());
    }

    private function query(TenantScope $tenant, string $table): BaseQuery
    {
        return Db::notDeleted($tenant->table($this->conn, $table), $table);
    }

    /**
     * @return array<string, mixed>|null
     */
    private function findById(TenantScope $tenant, string $table, int $id): ?array
    {
        $rows = $this->query($tenant, $table)->where('id', '=', $id)->order('id')->limit(1)->select()->toArray();

        return $rows[0] ?? null;
    }

    private function time(\DateTimeInterface $time): string
    {
        return $time->format(self::MICRO_FORMAT);
    }

    /**
     * ApiAccessLogRespVO（responseBody 列 Java 不写，恒为 null）。
     *
     * @param array<string, mixed> $row
     * @return array{
     *     id: int, traceId: string, userId: int, userType: int, applicationName: string, requestMethod: string,
     *     requestUrl: string, requestParams: ?string, responseBody: ?string, userIp: string, userAgent: string,
     *     operateModule: ?string, operateName: ?string, operateType: ?int, beginTime: ?\DateTimeImmutable,
     *     endTime: ?\DateTimeImmutable, duration: int, resultCode: int, resultMsg: ?string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    private function accessRespVO(array $row): array
    {
        return [
            'id' => (int) $row['id'],
            'traceId' => (string) $row['trace_id'],
            'userId' => (int) $row['user_id'],
            'userType' => (int) $row['user_type'],
            'applicationName' => (string) $row['application_name'],
            'requestMethod' => (string) $row['request_method'],
            'requestUrl' => (string) $row['request_url'],
            'requestParams' => self::text($row['request_params']),
            'responseBody' => self::text($row['response_body']),
            'userIp' => (string) $row['user_ip'],
            'userAgent' => (string) $row['user_agent'],
            'operateModule' => self::text($row['operate_module']),
            'operateName' => self::text($row['operate_name']),
            'operateType' => $row['operate_type'] === null ? null : (int) $row['operate_type'],
            'beginTime' => $this->parseTime($row['begin_time']),
            'endTime' => $this->parseTime($row['end_time']),
            'duration' => (int) $row['duration'],
            'resultCode' => (int) $row['result_code'],
            'resultMsg' => self::text($row['result_msg']),
            'createTime' => $this->parseTime($row['create_time']),
        ];
    }

    /**
     * ApiErrorLogRespVO（processUserId 在 Java VO 里是 Integer，列默认 0）。
     *
     * @param array<string, mixed> $row
     * @return array{
     *     id: int, traceId: string, userId: int, userType: int, applicationName: string, requestMethod: string,
     *     requestUrl: string, requestParams: string, userIp: string, userAgent: string,
     *     exceptionTime: ?\DateTimeImmutable, exceptionName: string, exceptionMessage: string,
     *     exceptionRootCauseMessage: string, exceptionStackTrace: string, exceptionClassName: string,
     *     exceptionFileName: string, exceptionMethodName: string, exceptionLineNumber: int, processStatus: int,
     *     processTime: ?\DateTimeImmutable, processUserId: ?int, createTime: ?\DateTimeImmutable,
     * }
     */
    private function errorRespVO(array $row): array
    {
        return [
            'id' => (int) $row['id'],
            'traceId' => (string) $row['trace_id'],
            'userId' => (int) $row['user_id'],
            'userType' => (int) $row['user_type'],
            'applicationName' => (string) $row['application_name'],
            'requestMethod' => (string) $row['request_method'],
            'requestUrl' => (string) $row['request_url'],
            'requestParams' => (string) $row['request_params'],
            'userIp' => (string) $row['user_ip'],
            'userAgent' => (string) $row['user_agent'],
            'exceptionTime' => $this->parseTime($row['exception_time']),
            'exceptionName' => (string) $row['exception_name'],
            'exceptionMessage' => (string) $row['exception_message'],
            'exceptionRootCauseMessage' => (string) $row['exception_root_cause_message'],
            'exceptionStackTrace' => (string) $row['exception_stack_trace'],
            'exceptionClassName' => (string) $row['exception_class_name'],
            'exceptionFileName' => (string) $row['exception_file_name'],
            'exceptionMethodName' => (string) $row['exception_method_name'],
            'exceptionLineNumber' => (int) $row['exception_line_number'],
            'processStatus' => (int) $row['process_status'],
            'processTime' => $this->parseTime($row['process_time']),
            'processUserId' => $row['process_user_id'] === null ? null : (int) $row['process_user_id'],
            'createTime' => $this->parseTime($row['create_time']),
        ];
    }

    private static function text(mixed $value): ?string
    {
        return $value === null ? null : (string) $value;
    }

    private function parseTime(mixed $value): ?\DateTimeImmutable
    {
        return Db::parseTime(self::text($value), $this->config->zone());
    }
}
