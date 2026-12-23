import { getLogger } from '../config/logger.js';
import type { RedisClient } from '../redis/redis.js';
import { decodeJsonBytes, JsonNumber, requireObject, type JsonValue } from '../web/json/json-decode.js';
import { toJacksonJson } from '../web/json/json-response.js';

const logger = getLogger('mq');

export interface SenderConfig {
  type: 'local' | 'redis' | 'rabbitmq' | 'kafka' | 'rocketmq';
  address: string;
  topic: string;
  group: string;
  exchange: string;
  queue: string;
}

export interface Push {
  sessionId?: string | null;
  connectionId?: string | null;
  userType: number | null;
  userId: bigint | null;
  messageType: string | null;
  messageContent: string | null;
  eventId: string | null;
  tenantId: bigint | null;
  timestamp: number | null;
}

type Protocol = 'websocket' | 'sse';
export type Receive = (body: Buffer, tenant?: string) => void;
export interface Transport {
  send(body: Buffer, headers: Record<string, string>): Promise<void>;
  close(): Promise<void>;
}
export interface Bus {
  publish(message: Push): Promise<void>;
  close(): Promise<void>;
}

function long(value: JsonValue | undefined): bigint | null {
  if (value == null) {
    return null;
  }
  const text = value instanceof JsonNumber ? value.source : value;
  if (typeof text !== 'string' || !/^-?\d+$/.test(text)) {
    throw new Error('非法推送编号');
  }
  const id = BigInt(text);
  if (BigInt.asIntN(64, id) !== id) {
    throw new Error('推送编号超出范围');
  }
  return id;
}

function text(value: JsonValue | undefined): string | null {
  if (value == null || typeof value === 'string') {
    return value ?? null;
  }
  throw new Error('非法推送文本');
}

/**
 * WebSocket 消息体没有租户时取租户头，SSE 只用消息体的租户。Java 在消费前先转换租户头（TenantRedisMessageInterceptor、
 * biz-tenant 的 InvocableHandlerMethod#parseTenantId），不合法时两种协议都不投递，消息体自带租户也一样。例外是 Redis 的空串
 * （当作没有头）和 RocketMQ（客户端吞掉钩子的异常）：只在 WebSocket 要取租户头时才转换，仍不合法就不投递，不变成系统级广播。
 */
export function decode(protocol: Protocol, type: SenderConfig['type'], body: Buffer, tenant?: string): Push {
  const outer = requireObject(decodeJsonBytes(body));
  const ws = protocol === 'websocket';
  const redis = type === 'redis';
  const m = redis && !ws ? requireObject(outer.message ?? null) : outer;
  const header = redis ? (outer.headers === undefined ? null : requireObject(outer.headers)['tenant-id']) : tenant;
  if (type !== 'rocketmq' && !(redis && header === '')) {
    long(header);
  }
  let tenantId = long(m.tenantId);
  if (ws && tenantId === null) {
    tenantId = long(header);
  }
  const target = text(ws ? m.sessionId : m.connectionId);
  return {
    ...(ws ? { sessionId: target } : { connectionId: target }),
    userType: m.userType == null ? null : Number(long(m.userType)),
    userId: long(m.userId),
    messageType: text(m.messageType),
    messageContent: text(m.messageContent),
    eventId: text(m.eventId),
    tenantId,
    timestamp: m.timestamp == null ? null : Number(long(m.timestamp)),
  };
}

export function encode(protocol: Protocol, type: SenderConfig['type'], message: Push) {
  const headers: Record<string, string> = {};
  if (message.tenantId !== null) {
    headers['tenant-id'] = String(message.tenantId);
  }
  let payload: unknown = message;
  if (type === 'redis') {
    payload = protocol === 'sse' ? { headers, message } : { headers, ...message };
  } else if (type === 'kafka' || type === 'rabbitmq') {
    const name = type === 'kafka' ? 'kafka.Kafka' : 'rabbitmq.RabbitMQ';
    headers.__TypeId__ = protocol === 'sse'
      ? 'cn.iocoder.yudao.framework.sse.core.message.SseMessage'
      : `cn.iocoder.yudao.framework.websocket.core.sender.${name}WebSocketMessage`;
  }
  return { body: Buffer.from(toJacksonJson(payload)), headers };
}

/** 启动时完成订阅。发布实例也只通过订阅回送，避免重复投递。 */
export async function subscribe(protocol: Protocol, config: SenderConfig, redis: RedisClient, deliver: (message: Push) => void): Promise<Bus | undefined> {
  const receive: Receive = (body, tenant) => {
    let message: Push;
    try {
      message = decode(protocol, config.type, body, tenant);
    } catch {
      logger.warn({ protocol }, '忽略无效推送消息');
      return;
    }
    try {
      deliver(message);
    } catch (error) {
      logger.error({ protocol, eventId: message.eventId, err: error }, '投递推送消息失败');
    }
  };
  let transport: Transport;
  switch (config.type) {
    case 'local':
      return;
    case 'redis': {
      const channel = protocol === 'sse' ? 'RedisSseMessage' : 'RedisWebSocketMessage';
      const sub = redis.duplicate();
      sub.on('error', () => logger.warn({}, 'Redis 推送订阅连接异常'));
      await sub.connect();
      await sub.subscribe(channel, (body) => receive(body), true);
      transport = {
        async send(body) { await redis.publish(channel, body); },
        async close() { await sub.close(); },
      };
      break;
    }
    case 'rabbitmq':
      transport = await (await import('./rabbitmq.js')).connect(config, receive);
      break;
    case 'kafka':
      transport = await (await import('./kafka.js')).connect(config, receive);
      break;
    case 'rocketmq':
      transport = await (await import('./rocketmq.js')).connect(config, receive);
      break;
  }
  return {
    async publish(message) {
      const { body, headers } = encode(protocol, config.type, message);
      await transport.send(body, headers);
    },
    close: transport.close,
  };
}
