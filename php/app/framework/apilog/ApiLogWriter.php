<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * 写入 API 日志（Java ApiAccessLogCommonApi、ApiErrorLogCommonApi），由 infra 的日志服务实现。
 */
interface ApiLogWriter
{
    /**
     * ApiAccessLogServiceImpl#createApiAccessLog：request_params 截到 8000、result_msg 截到 512，其它列不截断。
     */
    public function createApiAccessLog(ApiAccessLogRecord $log): void;

    /**
     * ApiErrorLogServiceImpl#createApiErrorLog：request_params 截到 8000，处理状态为未处理。
     */
    public function createApiErrorLog(ApiErrorLogRecord $log): void;
}
