<?php

declare(strict_types=1);

namespace app\framework\mq;

/** 同 Rust，从各分区的最新位置开始消费，不重放上一次网关的历史推送。 */
final class KafkaBroadcast implements Broadcast
{
    private \RdKafka\Conf $config;
    private readonly string $group;
    private ?\RdKafka\Producer $producer = null;
    private int $deliveryError = RD_KAFKA_RESP_ERR_NO_ERROR;

    public function __construct(string $brokers, private readonly string $topic, string $group)
    {
        $this->config = new \RdKafka\Conf();
        $this->config->set('bootstrap.servers', $brokers);
        $this->group = $group;
    }

    public function publish(string $body): void
    {
        if ($this->producer === null) {
            $this->config->set('message.timeout.ms', '3000');
            // flush 成功只表示回执都已处理，过期或被拒的消息要从投递回执里取错误。
            $this->config->setDrMsgCb(function (\RdKafka\Producer $producer, \RdKafka\Message $message): void {
                $this->deliveryError = $message->err;
            });
            $this->producer = new \RdKafka\Producer($this->config);
        }
        $this->producer->newTopic($this->topic)->produce(RD_KAFKA_PARTITION_UA, 0, $body);
        // 过期检查每秒一次，等待要比消息超时多留一轮。
        $flushed = $this->producer->flush(5000);
        if ($flushed !== RD_KAFKA_RESP_ERR_NO_ERROR || $this->deliveryError !== RD_KAFKA_RESP_ERR_NO_ERROR) {
            throw new \RuntimeException('Kafka 发送失败：' . rd_kafka_err2str($this->deliveryError ?: $flushed));
        }
    }

    public function subscribe(callable $deliver): void
    {
        $this->config->set('group.id', $this->group . '-' . bin2hex(random_bytes(8)));
        $this->config->set('enable.auto.commit', 'false');
        $consumer = new \RdKafka\KafkaConsumer($this->config);
        $metadata = $consumer->getMetadata(false, $consumer->newTopic($this->topic), 5000);
        $partitions = [];
        foreach ($metadata->getTopics() as $topic) {
            foreach ($topic->getPartitions() as $partition) {
                $partitions[] = new \RdKafka\TopicPartition($this->topic, $partition->getId(), RD_KAFKA_OFFSET_END);
            }
        }
        if (!$partitions) {
            throw new \RuntimeException('Kafka 主题尚未就绪');
        }
        $consumer->assign($partitions);
        while (true) {
            $message = $consumer->consume(1000);
            if ($message->err === RD_KAFKA_RESP_ERR_NO_ERROR) {
                if ($message->payload !== null) {
                    $deliver($message->payload);
                }
            } elseif (!in_array($message->err, [RD_KAFKA_RESP_ERR__TIMED_OUT, RD_KAFKA_RESP_ERR__PARTITION_EOF], true)) {
                throw new \RuntimeException('Kafka 消费失败');
            }
        }
    }
}
