import { randomUUID } from 'node:crypto';
import { connect as dial, type ChannelModel, type ConfirmChannel } from 'amqplib';
import { getLogger } from '../config/logger.js';
import type { Receive, SenderConfig, Transport } from './push.js';

export async function connect(config: SenderConfig, receive: Receive): Promise<Transport> {
  const warn = () => getLogger('mq').warn({}, 'RabbitMQ 推送连接异常');
  let publisher: ConfirmChannel;
  // 连接恢复后重新声明本实例的队列和订阅。
  async function setup(model: ChannelModel) {
    const channel = await model.createConfirmChannel();
    channel.on('error', warn);
    await channel.assertExchange(config.exchange, 'topic', { durable: true });
    const { queue } = await channel.assertQueue(config.queue + '-' + randomUUID(), { durable: true, autoDelete: true });
    await channel.bindQueue(queue, config.exchange, '');
    await channel.consume(queue, (msg) => {
      if (msg !== null) {
        receive(msg.content, msg.properties.headers?.['tenant-id']?.toString());
        channel.ack(msg);
      }
    });
    publisher = channel;
  }
  const connection = await dial(config.address, { recovery: { setup, initialMaxRetries: 0 } });
  connection.on('error', warn);
  return {
    send(body, headers) {
      return new Promise<void>((resolve, reject) => {
        publisher.publish(config.exchange, '', body, { contentType: 'application/json', persistent: true, headers },
          (err: Error | null) => err ? reject(err) : resolve());
      });
    },
    close: () => connection.close(),
  };
}
