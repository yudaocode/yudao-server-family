/**
 * 推送总线在消息服务器故障下的表现，连 scripts/mq.sh 本轮新建的 RabbitMQ 与 Kafka。故障用服务器自己的命令或 docker pause 注入，
 * 只作用于本轮容器。
 */
import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { promisify } from 'node:util';

import { connect as dial } from 'amqplib';
import { Kafka, logLevel } from 'kafkajs';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { type Bus, type Push, type SenderConfig, subscribe } from '../../src/framework/mq/push.js';
import type { RedisClient } from '../../src/framework/redis/redis.js';

const run = promisify(execFile);

function required(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(`缺少环境变量 ${name}，请通过 scripts/mq.sh 运行`);
  }
  return value;
}

const docker = (...args: string[]) => run('docker', ['--context', required('YUDAO_TEST_DOCKER_CONTEXT'), ...args]);
const rabbitmqctl = (...args: string[]) => docker('exec', required('YUDAO_TEST_RABBITMQ_CONTAINER'), 'rabbitmqctl', ...args);

function message(eventId: string): Push {
  return { sessionId: null, userType: 2, userId: 1n, messageType: 'mq-test', messageContent: '{}', eventId, tenantId: 1n, timestamp: Date.now() };
}

let bus: Bus | undefined;
let received: Array<string | null> = [];

async function open(type: 'rabbitmq' | 'kafka', address: string): Promise<SenderConfig> {
  const name = `it-${randomBytes(4).toString('hex')}`;
  const config: SenderConfig = { type, address, topic: name, group: name, exchange: name, queue: name };
  await reopen(config);
  return config;
}

async function reopen(config: SenderConfig): Promise<void> {
  received = [];
  bus = await subscribe('websocket', config, {} as RedisClient, (push) => {
    received.push(push.eventId);
  });
}

/** 反复发布，直到有一条在故障恢复之后送达。 */
async function untilDelivered(prefix: string, timeout: number): Promise<void> {
  let index = 0;
  await vi.waitFor(async () => {
    const eventId = `${prefix}-${index++}`;
    await bus!.publish(message(eventId));
    await vi.waitFor(() => expect(received).toContain(eventId), { timeout: 2_000, interval: 50 });
  }, { timeout, interval: 300 });
}

afterEach(async () => {
  await bus?.close();
  bus = undefined;
});

describe('RabbitMQ', () => {
  const address = required('YUDAO_TEST_RABBITMQ_URL');

  it('内存告警时发布限时失败，解除后恢复', async () => {
    await open('rabbitmq', address);
    await untilDelivered('before', 20_000);
    await rabbitmqctl('set_vm_memory_high_watermark', '0');
    try {
      const begin = Date.now();
      await expect(bus!.publish(message('blocked'))).rejects.toThrow('RabbitMQ 未在时限内确认推送消息');
      expect(Date.now() - begin).toBeLessThan(8_000);
    } finally {
      await rabbitmqctl('set_vm_memory_high_watermark', '0.6');
    }
    await untilDelivered('after', 30_000);
  });

  it('内存告警时关闭总线不会一直等待', async () => {
    await open('rabbitmq', address);
    await untilDelivered('before', 20_000);
    await rabbitmqctl('set_vm_memory_high_watermark', '0');
    try {
      await expect(bus!.publish(message('blocked'))).rejects.toThrow();
      const begin = Date.now();
      await bus!.close();
      expect(Date.now() - begin).toBeLessThan(8_000);
      bus = undefined;
    } finally {
      await rabbitmqctl('set_vm_memory_high_watermark', '0.6');
    }
  });

  it('连接被服务器断开、停止应用再启动，自动恢复订阅与发布', async () => {
    await open('rabbitmq', address);
    await untilDelivered('before', 20_000);
    await rabbitmqctl('close_all_connections', 'mq-test');
    await untilDelivered('reconnected', 30_000);
    await rabbitmqctl('stop_app');
    await expect(bus!.publish(message('down'))).rejects.toThrow();
    await rabbitmqctl('start_app');
    await untilDelivered('restarted', 60_000);
  });

  it('只删除交换机或队列（连接还在）：重新声明后恢复', async () => {
    const { exchange, queue } = await open('rabbitmq', address);
    await untilDelivered('before', 20_000);
    const admin = await dial(address);
    try {
      const channel = await admin.createChannel();
      await channel.deleteExchange(exchange);
      await untilDelivered('exchange', 30_000);
      const { stdout } = await rabbitmqctl('-q', 'list_queues', 'name');
      const names = stdout.split('\n').map((line) => line.trim()).filter((line) => line.startsWith(`${queue}-`));
      expect(names).toHaveLength(1);
      await channel.deleteQueue(names[0]!);
      await untilDelivered('queue', 30_000);
    } finally {
      await admin.close();
    }
  });
});

describe('Kafka', () => {
  const address = required('YUDAO_TEST_KAFKA_ADDRESS');

  it('主题已存在、账号没有创建权限时照常订阅与发布，不改分区数；主题不存在时按权限报错', async () => {
    const name = `it-${randomBytes(4).toString('hex')}`;
    const admin = new Kafka({ brokers: [address], logLevel: logLevel.NOTHING }).admin();
    await admin.connect();
    const container = required('YUDAO_TEST_KAFKA_CONTAINER');
    const acl = (...args: string[]) =>
      docker('exec', container, '/opt/kafka/bin/kafka-acls.sh', '--bootstrap-server', address, '--force', ...args);
    try {
      // 先正常收发一次，让服务器建好内部主题 __consumer_offsets；它也由下面被拒绝的匿名主体创建，缺少时消费组找不到协调者
      await open('kafka', address);
      await untilDelivered('warmup', 60_000);
      await bus!.close();
      await admin.createTopics({ topics: [{ topic: name, numPartitions: 3, replicationFactor: 1 }], waitForLeaders: true });
      // 集群与各主题都放行其它操作、只拒绝创建
      for (const resource of [['--cluster'], ['--topic', '*']]) {
        await acl('--add', '--allow-principal', 'User:*', '--operation', 'All', ...resource);
        await acl('--add', '--deny-principal', 'User:*', '--operation', 'Create', ...resource);
      }
      const config: SenderConfig = { type: 'kafka', address, topic: name, group: name, exchange: name, queue: name };
      await reopen(config);
      await untilDelivered('existing', 30_000);
      const { topics } = await admin.fetchTopicMetadata({ topics: [name] });
      expect(topics[0]!.partitions).toHaveLength(3);
      await expect(subscribe('websocket', { ...config, topic: `${name}-missing` }, {} as RedisClient, () => undefined)).rejects.toThrow();
    } finally {
      for (const resource of [['--cluster'], ['--topic', '*']]) {
        await acl('--remove', '--deny-principal', 'User:*', '--operation', 'Create', ...resource);
      }
      await admin.disconnect();
    }
  });

  it('服务器无响应时发布限时返回，恢复后继续投递', async () => {
    await open('kafka', address);
    await untilDelivered('before', 30_000);
    const container = required('YUDAO_TEST_KAFKA_CONTAINER');
    await docker('pause', container);
    try {
      const begin = Date.now();
      await bus!.publish(message('paused')); // 失败只记日志，同 Java
      expect(Date.now() - begin).toBeLessThan(8_000);
    } finally {
      await docker('unpause', container);
    }
    await untilDelivered('after', 60_000);
  });
});
