<?php

declare(strict_types=1);

namespace app\framework\mq;

use app\framework\config\YudaoConfig;
use app\framework\redis\RedisFactory;

final readonly class RedisBroadcast implements Broadcast
{
    public function __construct(private YudaoConfig $config, private string $channel) {}

    public function publish(string $body): void
    {
        RedisFactory::connect($this->config)->publish($this->channel, $body);
    }

    public function subscribe(callable $deliver): void
    {
        $redis = RedisFactory::connect($this->config);
        $redis->setOption(\Redis::OPT_READ_TIMEOUT, -1);
        $redis->subscribe([$this->channel], static function (\Redis $client, string $channel, string $body) use ($deliver): void {
            $deliver($body);
        });
    }
}
