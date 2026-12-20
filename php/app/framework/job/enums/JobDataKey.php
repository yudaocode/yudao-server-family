<?php

declare(strict_types=1);

namespace app\framework\job\enums;

/**
 * 执行描述的键（JobDataKeyEnum）：Java 放在 Quartz JobDataMap 里，本端是调度进程经标准输入交给执行进程的 JSON 键
 * （见 JobExecution）。
 */
final class JobDataKey
{
    public const string JOB_ID = 'jobId';
    public const string JOB_HANDLER_NAME = 'handlerName';
    public const string JOB_HANDLER_PARAM = 'handlerParam';
    public const string JOB_RETRY_COUNT = 'retryCount';
    public const string JOB_RETRY_INTERVAL = 'retryInterval';
}
