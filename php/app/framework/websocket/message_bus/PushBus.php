<?php

declare(strict_types=1);

namespace app\framework\websocket\message_bus;

use app\framework\config\YudaoConfig;
use app\framework\mq\Broadcast;
use app\framework\mq\KafkaBroadcast;
use app\framework\mq\RabbitBroadcast;
use app\framework\mq\RedisBroadcast;
use app\framework\mq\RocketBroadcast;
use app\framework\websocket\message_bus\channel\ChannelPublisher;
use app\framework\websocket\message_bus\channel\PushMessage;
use Channel\Client;
use Psr\Log\LoggerInterface;
use Workerman\Worker;

/** FPM 和演示监听器只发往本机 Channel。启用 MQ 时由独立进程发布、订阅，避免阻塞长连接。 */
final readonly class PushBus
{
    public const string DELIVERY = 'yudao.push.delivery';

    public function __construct(private string $protocol, private string $type) {}

    /** @return array<string, self> */
    public static function enabled(bool $webSocket, bool $sse): array
    {
        $buses = [];
        foreach (array_keys(array_filter(['websocket' => $webSocket, 'sse' => $sse])) as $protocol) {
            $type = strtolower(getenv('YUDAO_' . strtoupper($protocol) . '_SENDER_TYPE') ?: 'local');
            if ($type === 'local') {
                continue;
            }
            if (!in_array($type, ['redis', 'rabbitmq', 'kafka', 'rocketmq'], true)) {
                throw new \InvalidArgumentException("不支持的 $protocol 发送器");
            }
            if (($type === 'kafka' && !extension_loaded('rdkafka')) || ($type === 'rabbitmq' && !extension_loaded('amqp'))) {
                throw new \RuntimeException("未安装 $type 对应的 PHP 扩展");
            }
            $buses[$protocol] = new self($protocol, $type);
        }

        return $buses;
    }

    private function connect(YudaoConfig $config): Broadcast
    {
        $prefix = 'YUDAO_' . strtoupper($this->protocol) . '_SENDER_';
        $base = 'yudao-server-' . $this->protocol;
        $topic = getenv($prefix . 'TOPIC') ?: $base;
        $group = getenv($prefix . 'CONSUMER_GROUP') ?: $base . '-consumer';

        return match ($this->type) {
            'redis' => new RedisBroadcast($config, $this->protocol === 'sse' ? 'RedisSseMessage' : 'RedisWebSocketMessage'),
            'rabbitmq' => new RabbitBroadcast(
                getenv('YUDAO_RABBITMQ_URL') ?: 'amqp://guest:guest@127.0.0.1:5672/%2f',
                getenv($prefix . 'EXCHANGE') ?: $base . '-exchange',
                getenv($prefix . 'QUEUE') ?: $base . '-queue',
            ),
            'kafka' => new KafkaBroadcast(getenv('YUDAO_KAFKA_BOOTSTRAP_SERVERS') ?: '127.0.0.1:9092', $topic, $group),
            'rocketmq' => new RocketBroadcast(getenv('YUDAO_ROCKETMQ_NAME_SERVER') ?: '127.0.0.1:9876', $topic, $group),
            default => throw new \InvalidArgumentException('不支持的推送发送器'),
        };
    }

    public function start(YudaoConfig $config, LoggerInterface $logger): void
    {
        $sender = new Worker();
        $sender->name = $this->protocol . '-publisher';
        $sender->onWorkerStart = function () use ($config, $logger): void {
            Client::connect($config->channelHost, $config->channelPort);
            $publisher = null;
            Client::on(PushMessage::CHANNEL, function (mixed $json) use (&$publisher, $config, $logger): void { // @phpstan-ignore argument.type
                $message = PushMessage::fromJson($json);
                if ($message?->transport !== $this->protocol) {
                    return;
                }
                try {
                    $publisher ??= $this->connect($config);
                    $publisher->publish($this->encode($message));
                } catch (\Throwable $e) {
                    $publisher = null;
                    $logger->error('消息发布失败', ['broker' => $this->type, 'exception' => $e::class]);
                }
            });
        };
        $receiver = new Worker();
        $receiver->name = $this->protocol . '-subscriber';
        $receiver->onWorkerStart = function () use ($config, $logger): void {
            pcntl_async_signals(true);
            pcntl_signal(SIGINT, static function (): void {
                exit(0);
            });
            $local = new ChannelPublisher($config, $logger);
            try {
                $this->connect($config)->subscribe(function (string $body) use ($local): void {
                    $message = $this->decode($body);
                    if ($message !== null) {
                        $local->publish($message, self::DELIVERY);
                    }
                });
            } catch (\Throwable $e) {
                $logger->error('消息订阅中断', ['broker' => $this->type, 'exception' => $e::class]);
            }
            // 阻塞订阅结束后退出，由 Workerman 重新拉起。
            sleep(1);
            exit(1);
        };
    }

    public function encode(PushMessage $message): string
    {
        $payload = [
            $this->protocol === 'sse' ? 'connectionId' : 'sessionId' => null,
            'userType' => $message->userType, 'userId' => $message->userId,
            'messageType' => $message->type, 'messageContent' => $message->content,
            'eventId' => $message->eventId, 'tenantId' => $message->tenantId, 'timestamp' => $message->timestamp,
        ];
        if ($message->userId !== null && abs($message->userId) > 9007199254740991) {
            $payload['userId'] = (string) $message->userId;
        }
        if ($this->type === 'redis') {
            $headers = ['headers' => ['tenant-id' => (string) $message->tenantId]];
            $payload = $headers + ($this->protocol === 'sse' ? ['message' => $payload] : $payload);
        }

        return json_encode($payload, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE);
    }

    public function decode(string $body): ?PushMessage
    {
        $data = json_decode($body, true, 8);
        if (!is_array($data)) {
            return null;
        }
        $payload = $data['message'] ?? $data;
        if (!is_array($payload) || isset($payload['sessionId']) || isset($payload['connectionId'])) {
            return null;
        }
        $tenant = filter_var($payload['tenantId'] ?? $data['headers']['tenant-id'] ?? null, FILTER_VALIDATE_INT);
        $user = isset($payload['userId']) ? filter_var($payload['userId'], FILTER_VALIDATE_INT) : null;
        if ($tenant === false || $user === false || !is_int($payload['userType'] ?? null)
            || !is_string($payload['messageType'] ?? null) || !is_string($payload['messageContent'] ?? null)
            || !is_string($payload['eventId'] ?? null) || !is_int($payload['timestamp'] ?? null)) {
            return null;
        }

        return new PushMessage(
            $this->protocol,
            $tenant,
            $payload['userType'],
            $user,
            $payload['messageType'],
            $payload['messageContent'],
            $payload['eventId'],
            $payload['timestamp'],
        );
    }
}
