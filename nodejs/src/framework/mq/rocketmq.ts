import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { Producer, Consumer, Message } from 'ali-ons';
import * as httpclient from 'urllib';
import { getLogger } from '../config/logger.js';
import type { Receive, SenderConfig, Transport } from './push.js';

export async function connect({ address, group, topic }: SenderConfig, receive: Receive): Promise<Transport> {
  const warn = () => getLogger('mq').warn({}, 'RocketMQ 推送连接异常');
  const options = { httpclient, nameSrv: address.split(';'), instanceName: randomUUID() };
  const producer = new Producer({ ...options, producerGroup: group + '-producer' });
  const consumer = new Consumer({ ...options, consumerGroup: group, isBroadcast: true, persistent: false });
  producer.on('error', warn);
  consumer.on('error', warn);
  consumer.subscribe(topic, '*', async (msg) => {
    receive(msg.body, msg.properties['tenant-id']);
  });
  await Promise.all([producer.ready(), consumer.ready()]);
  // ready 仅表示客户端已启动，分配队列后才有可用的消费位置。
  const deadline = Date.now() + 15000;
  while (consumer.processQueueTable.size === 0) {
    if (Date.now() >= deadline) {
      throw new Error('RocketMQ 未分配推送队列');
    }
    await delay(50);
  }
  return {
    async send(body, headers) {
      const message = new Message(topic, body);
      Object.assign(message.properties, headers);
      await producer.send(message);
    },
    async close() {
      await consumer.close();
      await producer.close();
    },
  };
}
