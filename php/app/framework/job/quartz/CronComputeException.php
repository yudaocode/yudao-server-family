<?php

declare(strict_types=1);

namespace app\framework\job\quartz;

/**
 * 计算下一次触发时间时 Quartz 抛出的运行时异常（如秒字段只有逗号、取值集合为空时 first() 抛 NoSuchElementException）。
 * 文案同 Go Cron#NextAfter 返回的错误。
 */
final class CronComputeException extends \RuntimeException
{
    public function __construct(string $expression, string $javaException, ?\Throwable $previous = null)
    {
        parent::__construct(sprintf(
            '计算 CRON 表达式 %s 的下一次触发时间失败：%s',
            json_encode($expression, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE),
            $javaException,
        ), 0, $previous);
    }
}
