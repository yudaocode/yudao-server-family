<?php

declare(strict_types=1);

namespace app\framework\job;

/**
 * 已登记的处理器，对应 Java 里实现了 JobHandler 的 Spring Bean。Java 的「Bean 类型不正确」（1_001_001_007）在这里
 * 不会出现：名字要么登记过，要么没有（同 Go 的 HasHandler）。
 */
final class JobHandlerRegistry
{
    /** @var array<string, JobHandler> */
    private array $handlers = [];

    /**
     * @param list<JobHandler> $handlers
     */
    public function __construct(array $handlers)
    {
        foreach ($handlers as $handler) {
            if (isset($this->handlers[$handler->name()])) {
                throw new \LogicException('重复登记的定时任务处理器：' . $handler->name());
            }
            $this->handlers[$handler->name()] = $handler;
        }
    }

    public function has(string $name): bool
    {
        return isset($this->handlers[$name]);
    }

    public function get(string $name): ?JobHandler
    {
        return $this->handlers[$name] ?? null;
    }

    /**
     * @return list<string>
     */
    public function names(): array
    {
        return array_keys($this->handlers);
    }
}
