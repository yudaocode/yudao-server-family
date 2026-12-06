<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * infra_api_error_log 的一行（ApiErrorLogCreateReqDTO）。
 */
final readonly class ApiErrorLogRecord
{
    /**
     * @param ?int $operator 发生异常时的登录用户（写 creator、updater），匿名时为 null
     * @param int $tenantId 发生异常时的租户（切换租户后是访问的租户），没有时为 0
     */
    public function __construct(
        public int $userId,
        public int $userType,
        public string $requestMethod,
        public string $requestUrl,
        public string $requestParams,
        public string $userIp,
        public string $userAgent,
        public \DateTimeImmutable $exceptionTime,
        public ApiException $exception,
        public ?int $operator,
        public int $tenantId,
    ) {}
}
