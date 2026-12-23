import { describe, expect, it } from 'vitest';
import type { RedisClient } from '../redis/redis.js';
import { encodeMessage, type SseMessage } from '../sse/sse-encoder.js';
import { decode, encode, subscribe, type Push, type SenderConfig } from './push.js';
import { within } from './within.js';

describe('Java 推送消息', () => {
  for (const protocol of ['websocket', 'sse'] as const) {
    for (const type of ['redis', 'rabbitmq', 'kafka', 'rocketmq'] as const) {
      it(`${protocol} / ${type} 大整数、租户和消息头`, () => {
        const field = protocol === 'websocket' ? 'sessionId' : 'connectionId';
        const plain = `{"${field}":null,"userType":2,"userId":"9007199254740993","messageType":"notice-push","messageContent":"{\\"id\\":1}","eventId":"e1","tenantId":1,"timestamp":1700000000000}`;
        const redis = protocol === 'sse'
          ? `{"headers":{"tenant-id":"1"},"message":${plain}}`
          : `{"headers":{"tenant-id":"1"},${plain.slice(1)}`;
        const sample = type === 'redis' ? redis : plain;
        const message = decode(protocol, type, Buffer.from(sample));
        expect(message.userId).toBe(9007199254740993n);
        const { headers, body } = encode(protocol, type, message);
        expect(body.toString()).toBe(sample);
        expect(headers['tenant-id']).toBe('1');
        expect('__TypeId__' in headers).toBe(type === 'kafka' || type === 'rabbitmq');
      });
    }
  }
  it('WebSocket 才从头取租户，非法编号不能退化为广播', () => {
    const body = Buffer.from('{"messageType":"x","userType":2}');
    expect(decode('websocket', 'kafka', body, '5').tenantId).toBe(5n);
    expect(decode('sse', 'kafka', body, '5').tenantId).toBeNull();
    expect(() => decode('websocket', 'kafka', body, 'bad')).toThrow();
    expect(() => decode('websocket', 'kafka', Buffer.from('{"messageType":"x","userId":1.2}'))).toThrow();
  });
  // Java 在消费前转换租户头：Redis 的空串当作没有头，Kafka、RabbitMQ 的空串转换失败；RocketMQ 客户端吞掉钩子的异常
  for (const protocol of ['websocket', 'sse'] as const) {
    const receive = (type: SenderConfig['type'], tenantId: number | null, header: unknown) => {
      const message = { userType: 2, messageType: 'x', tenantId };
      const redis = protocol === 'sse' ? { headers: header, message } : { headers: header, ...message };
      return type === 'redis'
        ? decode(protocol, type, Buffer.from(JSON.stringify(redis)))
        : decode(protocol, type, Buffer.from(JSON.stringify(message)), header as string | undefined);
    };
    it(`${protocol}：租户头不合法时不投递，消息体自带租户也一样`, () => {
      for (const tenantId of [null, 1]) {
        for (const header of ['oops', '1.5', '9223372036854775808']) {
          expect(() => receive('redis', tenantId, { 'tenant-id': header })).toThrow();
          expect(() => receive('kafka', tenantId, header)).toThrow();
          expect(() => receive('rabbitmq', tenantId, header)).toThrow();
        }
        expect(() => receive('redis', tenantId, null)).toThrow();
        expect(() => receive('kafka', tenantId, '')).toThrow();
        expect(() => receive('rabbitmq', tenantId, '')).toThrow();
      }
    });
    it(`${protocol}：租户头合法、没有或不起作用时照常投递`, () => {
      for (const type of ['kafka', 'rabbitmq', 'rocketmq'] as const) {
        expect(receive(type, null, undefined).tenantId).toBeNull();
        expect(receive(type, 1, '2').tenantId).toBe(1n);
      }
      expect(receive('redis', null, undefined).tenantId).toBeNull();
      expect(receive('redis', null, {}).tenantId).toBeNull();
      expect(receive('redis', 1, { 'tenant-id': '' }).tenantId).toBe(1n);
      expect(receive('rocketmq', 1, 'oops').tenantId).toBe(1n);
    });
  }
  it('WebSocket 消息体没有租户时，Redis 的空串头和 RocketMQ 的非法头不变成系统级广播', () => {
    expect(() => decode('websocket', 'redis', Buffer.from('{"headers":{"tenant-id":""},"userType":2}'))).toThrow();
    expect(() => decode('websocket', 'rocketmq', Buffer.from('{"userType":2}'), 'oops')).toThrow();
  });
  it('缺少的字段都是 null，照常投递（WebSocketPushMessage、SseMessage 的字段没有必填）', () => {
    const body = Buffer.from('{"userType":2,"userId":1,"timestamp":null}');
    expect(decode('websocket', 'kafka', body)).toEqual({
      sessionId: null, userType: 2, userId: 1n, messageType: null, messageContent: null, eventId: null, tenantId: null, timestamp: null,
    });
    expect(encodeMessage(decode('sse', 'kafka', body) as SseMessage)).toBe(
      'event:message\ndata:{"type":null,"content":null,"eventId":null,"timestamp":null}\n\n',
    );
  });
  it('会话编号为空串时同没有（StrUtil.isNotEmpty）', () => {
    expect(decode('websocket', 'kafka', Buffer.from('{"sessionId":"","userType":2}')).sessionId).toBe('');
  });
  it('无效消息不投递；一次投递出错不影响后续消息', async () => {
    let receive!: (body: Buffer) => void;
    const redis = {
      duplicate: () => ({
        on: () => undefined,
        connect: () => Promise.resolve(),
        subscribe: (_channel: string, listener: typeof receive) => {
          receive = listener;
          return Promise.resolve();
        },
      }),
    } as unknown as RedisClient;
    const delivered: Array<string | null> = [];
    await subscribe('websocket', { type: 'redis' } as SenderConfig, redis, ({ messageType }: Push) => {
      delivered.push(messageType);
      if (messageType === 'bad') {
        throw new Error('投递失败');
      }
    });
    for (const body of ['{', '{"messageType":"bad"}', '{"messageType":"good"}']) {
      receive(Buffer.from(body));
    }
    expect(delivered).toEqual(['bad', 'good']);
  });
  it('等待确认限时，按时完成时原样返回', async () => {
    await expect(within(new Promise(() => undefined), '超时', 20)).rejects.toThrow('超时');
    await expect(within(Promise.resolve(1), '超时', 20)).resolves.toBe(1);
    await expect(within(Promise.reject(new Error('原错误')), '超时', 20)).rejects.toThrow('原错误');
  });
});
