<?php

declare(strict_types=1);

namespace app\framework\mq;

/** 每台网关一个独占队列，断开时由 RabbitMQ 回收。 */
final class RabbitBroadcast implements Broadcast
{
    private const float TIMEOUT_SECONDS = 3.0;

    /** @var array<string, string|int|float> */
    private array $credentials;
    private ?\AMQPExchange $exchange = null;

    public function __construct(string $url, private readonly string $name, private readonly string $queue)
    {
        $uri = parse_url($url);
        if (!$uri || ($uri['scheme'] ?? '') !== 'amqp' || !isset($uri['host'])) {
            throw new \InvalidArgumentException('YUDAO_RABBITMQ_URL 需要 amqp 地址');
        }
        $this->credentials = [
            'host' => $uri['host'], 'port' => $uri['port'] ?? 5672,
            'login' => rawurldecode($uri['user'] ?? 'guest'), 'password' => rawurldecode($uri['pass'] ?? 'guest'),
            'vhost' => rawurldecode(substr($uri['path'] ?? '', 1)) ?: '/',
            'connect_timeout' => self::TIMEOUT_SECONDS, 'write_timeout' => self::TIMEOUT_SECONDS,
            'rpc_timeout' => self::TIMEOUT_SECONDS,
        ];
    }

    public function publish(string $body): void
    {
        // 空闲期间断开的连接往往在写出之后才报错。先用幂等的声明确认连接可用，此时消息还没有写出，换连接不会重复。
        try {
            $this->exchange?->declareExchange();
        } catch (\AMQPException) {
            $this->exchange = null;
        }
        if ($this->exchange === null) {
            $this->exchange = $this->connect();
            $this->exchange->getChannel()->confirmSelect();
        }
        $confirmed = false;
        $channel = $this->exchange->getChannel();
        $channel->setConfirmCallback(
            static function () use (&$confirmed): bool {
                $confirmed = true;

                return false;
            },
            static fn(): bool => false,
        );
        $this->exchange->publish($body, '', AMQP_NOPARAM, ['content_type' => 'application/json']);
        $channel->waitForConfirm(self::TIMEOUT_SECONDS);
        if (!$confirmed) {
            throw new \RuntimeException('RabbitMQ 未接收消息');
        }
    }

    public function subscribe(callable $deliver): void
    {
        // 阻塞消费时由客户端库收发心跳，对端失联后抛异常重连。
        $queue = new \AMQPQueue($this->connect(['heartbeat' => 30])->getChannel());
        $queue->setName($this->queue . '-' . bin2hex(random_bytes(12)));
        $queue->setFlags(AMQP_EXCLUSIVE | AMQP_AUTODELETE);
        $queue->declareQueue();
        $queue->bind($this->name, '');
        $queue->consume(static function (\AMQPEnvelope $envelope, \AMQPQueue $queue) use ($deliver): void {
            $deliver($envelope->getBody());
            $queue->ack($envelope->getDeliveryTag() ?? throw new \RuntimeException('RabbitMQ 缺少投递标识'));
        });
    }

    /** @param array<string, int> $options */
    private function connect(array $options = []): \AMQPExchange
    {
        $connection = new \AMQPConnection($options + $this->credentials);
        $connection->connect();
        $exchange = new \AMQPExchange(new \AMQPChannel($connection));
        $exchange->setName($this->name);
        $exchange->setType(AMQP_EX_TYPE_TOPIC);
        $exchange->setFlags(AMQP_DURABLE);
        $exchange->declareExchange();

        return $exchange;
    }
}
