<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 定时任务处理器（Java JobHandler）。Java 以 Spring Bean 名查找处理器，这里以 name() 登记在 JobHandlerRegistry 里。
 *
 * 处理器在执行进程里运行，不依赖请求上下文；租户、用户这类值不放在静态属性里（php/AGENTS.md 第 5 节）。
 */
interface JobHandler
{
    /** Java Bean 名（类名首字母小写），即 infra_job.handler_name。 */
    public function name(): string;

    /**
     * @param string|null $param infra_job.handler_param
     * @return string|null 成功时写入执行日志的结果，null 时不写结果
     */
    public function execute(?string $param): ?string;
}
