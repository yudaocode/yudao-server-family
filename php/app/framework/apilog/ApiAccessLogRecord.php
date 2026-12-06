<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * infra_api_access_log 的一行（ApiAccessLogCreateReqDTO）。
 */
final readonly class ApiAccessLogRecord
{
    /**
     * @param ?string $requestParams null 时不写（@ApiAccessLog(requestEnable = false)），列为 NULL
     * @param ?int $operateType 没有匹配到处理器时为 null（列默认 0），模块、操作名同样为 null
     * @param int $tenantId 请求的租户编号（与路由是否忽略租户无关；切换租户时为用户自己的租户），没有时为 0
     */
    public function __construct(
        public int $userId,
        public int $userType,
        public string $requestMethod,
        public string $requestUrl,
        public ?string $requestParams,
        public string $userIp,
        public string $userAgent,
        public ?string $operateModule,
        public ?string $operateName,
        public ?int $operateType,
        public \DateTimeImmutable $beginTime,
        public \DateTimeImmutable $endTime,
        public int $duration,
        public int $resultCode,
        public string $resultMsg,
        public int $tenantId,
    ) {}
}
