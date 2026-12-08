<?php

declare(strict_types=1);

namespace app\framework\web;

use Psr\Log\LoggerInterface;
use think\App;
use think\event\HttpEnd;

/**
 * 响应发出之后再执行的任务（Java 用 @Async 线程池、Go 用后台 goroutine 的场景，如短信的渠道请求）：第一次登记时监听
 * ThinkPHP 的 HttpEnd 事件；入口在 `$response->send()`（FPM 下 fastcgi_finish_request 已把响应交给客户端）之后调用
 * `$http->end()`，按登记顺序逐个执行。任务抛出的异常只记日志（不带异常消息，可能含参数），不影响其它任务，也不影响
 * HttpEnd 之后的中间件 end（API 访问日志）。
 *
 * 容器按请求创建（FPM），本实例在一次请求内共享；不在 HTTP 请求里（单元测试、命令行）时由调用方 runPending。
 */
final class AfterResponse
{
    /** @var list<array{0: string, 1: \Closure(): void}> */
    private array $tasks = [];
    private bool $listening = false;

    public function __construct(
        private readonly App $app,
        private readonly LoggerInterface $logger,
    ) {}

    /**
     * @param \Closure(): void $task
     */
    public function defer(string $name, \Closure $task): void
    {
        $this->tasks[] = [$name, $task];
        if (!$this->listening) {
            $this->listening = true;
            $this->app->event->listen(HttpEnd::class, function (): void {
                $this->runPending();
            });
        }
    }

    /**
     * 执行已登记、尚未执行的任务（任务里再登记的也会执行）。
     */
    public function runPending(): void
    {
        while ($this->tasks !== []) {
            [$name, $task] = array_shift($this->tasks);
            try {
                $task();
            } catch (\Throwable $e) {
                $this->logger->error('[afterResponse][后台任务异常]', ['task' => $name, 'exception' => $e::class]);
            }
        }
    }

    public function pending(): int
    {
        return count($this->tasks);
    }
}
