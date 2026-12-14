<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * Cron 表达式不能解析（Quartz new CronExpression 抛 ParseException）。消息同 Go ErrInvalidCron 与 Java 错误码
 * JOB_CRON_EXPRESSION_VALID 的文案；Quartz 的原因（ParseException 原文或 Java 运行时异常类名）只在 getReason()。
 */
final class InvalidCronException extends \RuntimeException
{
    public function __construct(private readonly string $reason, ?\Throwable $previous = null)
    {
        parent::__construct('CRON 表达式不正确', 0, $previous);
    }

    public function getReason(): string
    {
        return $this->reason;
    }
}
