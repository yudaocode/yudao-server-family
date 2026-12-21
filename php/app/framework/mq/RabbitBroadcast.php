<?php

declare(strict_types=1);

namespace app\framework\mq;

/** 每台网关一个独占队列，断开时由 RabbitMQ 回收。 */
final class RabbitBroadcast implements Broadcast
{
    private \AMQPExchange $exchange;
    private \AMQPChannel $channel;

    public function __construct(string $url, private readonly string $name, private readonly string $queue)
    {
        $uri = parse_url($url);
        if (!$uri || ($uri['scheme'] ?? '') !== 'amqp' || !isset($uri['host'])) {
            throw new \InvalidArgumentException('YUDAO_RABBITMQ_URL 需要 amqp 地址');
        }
        $connection = new \AMQPConnection([
            'host' => $uri['host'], 'port' => $uri['port'] ?? 5672,
            'login' => rawurldecode($uri['user'] ?? 'guest'), 'password' => rawurldecode($uri['pass'] ?? 'guest'),
            'vhost' => rawurldecode(substr($uri['path'] ?? '', 1)) ?: '/',
            'connect_timeout' => 3.0,
        ]);
        $connection->connect();
        $this->channel = new \AMQPChannel($connection);
        $this->exchange = new \AMQPExchange($this->channel);
        $this->exchange->setName($name);
        $this->exchange->setType(AMQP_EX_TYPE_TOPIC);
        $this->exchange->setFlags(AMQP_DURABLE);
        $this->exchange->declareExchange();
    }

    public function publish(string $body): void
    {
        $this->exchange->publish($body, '', AMQP_NOPARAM, ['content_type' => 'application/json']);
    }

    public function subscribe(callable $deliver): void
    {
        $queue = new \AMQPQueue($this->channel);
        $queue->setName($this->queue . '-' . bin2hex(random_bytes(12)));
        $queue->setFlags(AMQP_EXCLUSIVE | AMQP_AUTODELETE);
        $queue->declareQueue();
        $queue->bind($this->name, '');
        $queue->consume(static function (\AMQPEnvelope $envelope, \AMQPQueue $queue) use ($deliver): void {
            $deliver($envelope->getBody());
            $queue->ack($envelope->getDeliveryTag() ?? throw new \RuntimeException('RabbitMQ 缺少投递标识'));
        });
    }
}
