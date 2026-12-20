<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * API 错误日志的处理状态（ApiErrorLogProcessStatusEnum）。
 */
final class ApiErrorLogProcessStatus
{
    /** 未处理。 */
    public const int INIT = 0;
    /** 已处理。 */
    public const int DONE = 1;
    /** 已忽略。 */
    public const int IGNORE = 2;
}
