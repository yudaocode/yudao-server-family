import { randomUUID } from 'node:crypto';
import { Kafka, logLevel, Partitioners } from 'kafkajs';
import { getLogger } from '../config/logger.js';
import type { Receive, SenderConfig, Transport } from './push.js';
import { within } from './within.js';

export async function connect({ address, group, topic }: SenderConfig, receive: Receive): Promise<Transport> {
  const kafka = new Kafka({ brokers: address.split(','), logLevel: logLevel.NOTHING });
  let offsets: { partition: number; offset: string }[];
  const admin = kafka.admin();
  await admin.connect();
  try {
    // 主题已由运维建好时不发创建请求，不要求账号有创建权限。
    if (!(await admin.listTopics()).includes(topic)) {
      await admin.createTopics({ topics: [{ topic, numPartitions: 1, replicationFactor: 1 }] });
    }
    offsets = await admin.fetchTopicOffsets(topic);
  } finally {
    await admin.disconnect();
  }
  // 每个实例单独消费全部分区。建组前固定起始偏移，避免首次拉取前漏掉推送。
  const groupId = group + '-' + randomUUID();
  const producer = kafka.producer({ createPartitioner: Partitioners.DefaultPartitioner });
  const consumer = kafka.consumer({ groupId });
  await producer.connect();
  await consumer.connect();
  await consumer.subscribe({ topic });
  const running = consumer.run({
    eachMessage: async ({ message }) => {
      if (message.value !== null) {
        receive(message.value, message.headers?.['tenant-id']?.toString());
      }
    },
  });
  for (const { partition, offset } of offsets) {
    consumer.seek({ topic, partition, offset });
  }
  await running;
  return {
    async send(value, headers) {
      try {
        await within(producer.send({ topic, messages: [{ value, headers }] }), 'Kafka 未在时限内确认推送消息');
      } catch {
        getLogger('mq').error({}, 'Kafka 发布推送消息失败');
      }
    },
    async close() {
      await consumer.disconnect();
      await producer.disconnect();
    },
  };
}
