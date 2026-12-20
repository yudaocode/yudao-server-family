<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 定时任务的状态（JobStatusEnum）。
 */
final class JobStatus
{
    /** 初始化中。 */
    public const int INIT = 0;
    /** 开启。 */
    public const int NORMAL = 1;
    /** 暂停。 */
    public const int STOP = 2;
}
