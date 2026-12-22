import { randomUUID } from 'node:crypto';
import { connect as dial, type ChannelModel, type ConfirmChannel } from 'amqplib';
import { getLogger } from '../config/logger.js';
import type { Receive, SenderConfig, Transport } from './push.js';
import { within } from './within.js';

export async function connect(config: SenderConfig, receive: Receive): Promise<Transport> {
  const warn = () => getLogger('mq').warn({}, 'RabbitMQ 推送连接异常');
  let publisher: ConfirmChannel;
  // 连接恢复后重新声明本实例的队列和订阅。
  async function setup(model: ChannelModel) {
    // 只有通道关闭或订阅被取消（交换机、队列被删）时连接还在，amqplib 不会重建：主动断开，走同一条恢复路径。
    // 连接本身已断开或正在关闭时 close 报错，忽略。
    const reconnect = () => void model.close().catch(() => undefined);
    const channel = await model.createConfirmChannel();
    channel.on('error', warn);
    channel.on('close', reconnect);
    await channel.assertExchange(config.exchange, 'topic', { durable: true });
    const { queue } = await channel.assertQueue(config.queue + '-' + randomUUID(), { durable: true, autoDelete: true });
    await channel.bindQueue(queue, config.exchange, '');
    await channel.consume(queue, (msg) => {
      if (msg === null) {
        warn();
        reconnect();
        return;
      }
      receive(msg.content, msg.properties.headers?.['tenant-id']?.toString());
      channel.ack(msg);
    });
    publisher = channel;
  }
  const connection = await dial(config.address, { recovery: { setup, initialMaxRetries: 0 } });
  connection.on('error', warn);
  return {
    // 服务器内存、磁盘告警时不再读取发布连接，确认一直不来，限时等待。
    send(body, headers) {
      return within(new Promise<void>((resolve, reject) => {
        publisher.publish(config.exchange, '', body, { contentType: 'application/json', persistent: true, headers },
          (err: Error | null) => err ? reject(err) : resolve());
      }), 'RabbitMQ 未在时限内确认推送消息');
    },
    close: () => within(connection.close(), 'RabbitMQ 未在时限内关闭连接').catch(warn),
  };
}
