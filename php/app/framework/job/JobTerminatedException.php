<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 执行进程在处理器运行期间收到终止信号（调度进程停止、等待超时之后），由信号处理函数抛出，让执行日志记为失败而不是停在运行中。
 */
final class JobTerminatedException extends \RuntimeException
{
    public function __construct()
    {
        parent::__construct('执行进程收到终止信号，处理器被中断');
    }
}
