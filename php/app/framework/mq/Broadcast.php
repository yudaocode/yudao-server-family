<?php

declare(strict_types=1);

namespace app\framework\mq;

/** 每个网关独立接收新消息，广播不在实例间分摊。发布与订阅运行在不同的 Worker。 */
interface Broadcast
{
    public function publish(string $body): void;

    /** @param callable(string): void $deliver */
    public function subscribe(callable $deliver): void;
}
