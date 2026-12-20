<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 定时任务日志的执行状态（JobLogStatusEnum）。
 */
final class JobLogStatus
{
    /** 运行中。 */
    public const int RUNNING = 0;
    /** 成功。 */
    public const int SUCCESS = 1;
    /** 失败。 */
    public const int FAILURE = 2;
}
