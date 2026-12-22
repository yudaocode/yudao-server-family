<?php

declare(strict_types=1);

namespace app\framework\mq;

/** RocketMQ 经典 Remoting 协议。各网关独立拉取全部队列，不向 Broker 提交共享进度。 */
final class RocketBroadcast implements Broadcast
{
    private const int SEND_MESSAGE = 10;
    private const int PULL_MESSAGE = 11;
    private const int GET_MAX_OFFSET = 30;
    private const int GET_ROUTEINFO_BY_TOPIC = 105;

    /** Broker 与 NameServer 默认关闭空闲 120 秒的连接，这里没有心跳，提前重建。 */
    private const int IDLE_SECONDS = 60;

    /** @var array<string, resource> */
    private array $connections = [];

    /** @var array<string, int> 地址 => 最近一次收到应答的时刻（hrtime 秒） */
    private array $usedAt = [];
    private int $opaque = 0;
    private int $nextQueue = 0;
    private int $refreshAt = 0;

    /** @var array<string, array{string, int}> Broker 名称和队列编号 => 地址、队列编号 */
    private array $queues = [];

    public function __construct(
        private readonly string $nameserver,
        private readonly string $topic,
        private readonly string $group,
    ) {}

    public function publish(string $body): void
    {
        $queues = array_values($this->queues(true));
        [$broker, $queue] = $queues[$this->nextQueue++ % count($queues)];
        $tenant = json_decode($body, true, 8, JSON_THROW_ON_ERROR)['tenantId'] ?? null;
        $this->request($broker, self::SEND_MESSAGE, [
            'producerGroup' => $this->group . '-producer',
            'defaultTopic' => 'TBW102', 'defaultTopicQueueNums' => 4, 'queueId' => $queue,
            'sysFlag' => 0, 'flag' => 0, 'bornTimestamp' => (int) (microtime(true) * 1000),
            'properties' => $tenant === null ? '' : "tenant-id\x01$tenant\x02",
            'reconsumeTimes' => 0, 'unitMode' => 'false', 'batch' => 'false',
        ], $body);
    }

    public function subscribe(callable $deliver): void
    {
        $offsets = [];
        $version = (int) (microtime(true) * 1000);
        for (;;) {
            $queues = $this->queues(false);
            $offsets = array_intersect_key($offsets, $queues);
            foreach ($queues as $key => [$broker, $queue]) {
                if (!isset($offsets[$key])) {
                    [$fields] = $this->request($broker, self::GET_MAX_OFFSET, ['queueId' => $queue]);
                    $offsets[$key] = $fields['offset'];
                }
            }
            $idle = true;
            foreach ($queues as $key => [$broker, $queue]) {
                // FLAG_SUBSCRIPTION：请求自带订阅表达式，不挂起某个空队列而阻塞其它队列。
                [$fields, $records] = $this->request($broker, self::PULL_MESSAGE, [
                    'consumerGroup' => $this->group, 'queueId' => $queue, 'queueOffset' => $offsets[$key],
                    'maxMsgNums' => 32, 'sysFlag' => 4, 'commitOffset' => 0, 'suspendTimeoutMillis' => 0,
                    'subscription' => '*', 'subVersion' => $version, 'expressionType' => 'TAG',
                ]);
                $offsets[$key] = $fields['nextBeginOffset'];
                if ($records !== '') {
                    $idle = false;
                    $this->deliverRecords($records, $deliver);
                }
            }
            if ($idle) {
                usleep(100_000);
            }
        }
    }

    /** @return array<string, array{string, int}> */
    private function queues(bool $write): array
    {
        if (time() < $this->refreshAt) {
            return $this->queues;
        }
        [, $body] = $this->request($this->nameserver, self::GET_ROUTEINFO_BY_TOPIC, []);
        // Fastjson 的 brokerAddrs 可能用未加引号的数字作为键，0 是主节点。
        $route = json_decode(preg_replace('/([{,])\s*(\d+)\s*:/', '$1"$2":', $body) ?? '', true, 32, JSON_THROW_ON_ERROR);
        $brokers = [];
        foreach ($route['brokerDatas'] as $broker) {
            $brokers[$broker['brokerName']] = $broker['brokerAddrs'][0] ?? null;
        }
        $queues = [];
        foreach ($route['queueDatas'] as $data) {
            $name = $data['brokerName'];
            if (!isset($brokers[$name]) || !($data['perm'] & ($write ? 2 : 4))) {
                continue;
            }
            $count = $data[$write ? 'writeQueueNums' : 'readQueueNums'];
            for ($i = 0; $i < $count; ++$i) {
                $queues["$name:$i"] = [$brokers[$name], $i];
            }
        }
        if (!$queues) {
            throw new \RuntimeException('RocketMQ 主题没有可用队列');
        }
        $this->queues = $queues;
        $this->refreshAt = time() + 30;

        return $queues;
    }

    /**
     * RemotingCommand：网络字节序的帧长、JSON 头长、头、正文。每条连接串行请求。
     * @param array<string, int|string> $fields
     * @return array{array<string, string>, string}
     */
    private function request(string $address, int $code, array $fields, string $body = ''): array
    {
        // 请求还没有写出，换新连接不会重复发送；写出之后失败不重发。
        if (isset($this->connections[$address])
            && (hrtime()[0] - ($this->usedAt[$address] ?? hrtime()[0]) >= self::IDLE_SECONDS || feof($this->connections[$address]))) {
            fclose($this->connections[$address]);
            unset($this->connections[$address]);
        }
        if (!isset($this->connections[$address])) {
            $stream = stream_socket_client('tcp://' . $address, timeout: 3);
            if (!$stream) {
                throw new \RuntimeException('RocketMQ 连接失败');
            }
            stream_set_timeout($stream, 3);
            $this->connections[$address] = $stream;
        }
        $stream = $this->connections[$address];
        $header = json_encode([
            'code' => $code, 'language' => 'PHP', 'version' => 433, 'opaque' => ++$this->opaque, 'flag' => 0,
            'extFields' => ['topic' => $this->topic] + array_map('strval', $fields),
        ], JSON_THROW_ON_ERROR);
        $packet = pack('NN', 4 + strlen($header) + strlen($body), strlen($header)) . $header . $body;
        for ($sent = 0; $sent < strlen($packet); $sent += $n) {
            $n = fwrite($stream, substr($packet, $sent));
            if (!$n) {
                throw new \RuntimeException('RocketMQ 写入失败');
            }
        }
        $length = unpack('Nsize/Nheader', $this->read($stream, 8));
        if (!$length || $length['size'] > 16 * 1024 * 1024 || $length['header'] > $length['size'] - 4) {
            throw new \RuntimeException('RocketMQ 帧长度错误');
        }
        $head = json_decode($this->read($stream, $length['header']), true, 16, JSON_THROW_ON_ERROR);
        $payload = $this->read($stream, $length['size'] - 4 - $length['header']);
        // 空队列、过滤后重试、队列位置修正都返回下一次消费位置。
        $allowed = $code === self::PULL_MESSAGE ? [0, 19, 20, 21] : [0];
        if ($head['opaque'] !== $this->opaque || !in_array($head['code'], $allowed, true)) {
            throw new \RuntimeException("RocketMQ 请求失败：$code / " . $head['code']);
        }
        $this->usedAt[$address] = hrtime()[0];

        return [$head['extFields'] ?? [], $payload];
    }

    /** @param resource $stream */
    private function read($stream, int $size): string
    {
        $data = stream_get_contents($stream, $size);
        if ($data === false || strlen($data) !== $size) {
            throw new \RuntimeException('RocketMQ 响应不完整');
        }

        return $data;
    }

    /** @param callable(string): void $deliver */
    private function deliverRecords(string $records, callable $deliver): void
    {
        // MessageDecoder：按整条记录长度跳过主题和属性，IPv6 地址各多占 12 字节。
        for ($pos = 0; $pos < strlen($records); $pos += $record['size']) {
            $record = unpack('Nsize/x32/Nflags', $records, $pos);
            if (!$record || $record['size'] < 88 || $pos + $record['size'] > strlen($records)) {
                throw new \RuntimeException('RocketMQ 消息长度错误');
            }
            $flags = $record['flags'];
            $start = 88 + (($flags & 16) ? 12 : 0) + (($flags & 32) ? 12 : 0);
            $size = unpack('Nsize', $records, $pos + $start - 4)['size'] ?? -1;
            if ($size < 0 || $start + $size > $record['size']) {
                throw new \RuntimeException('RocketMQ 消息正文长度错误');
            }
            $body = substr($records, $pos + $start, $size);
            if ($flags & 1) {
                $body = gzuncompress($body, 16 * 1024 * 1024);
                if ($body === false) {
                    throw new \RuntimeException('RocketMQ 消息解压失败');
                }
            }
            $deliver($body);
        }
    }
}
