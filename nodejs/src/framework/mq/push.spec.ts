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
        const message = decode(protocol, type === 'redis', Buffer.from(sample));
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
    expect(decode('websocket', false, body, '5').tenantId).toBe(5n);
    expect(decode('sse', false, body, '5').tenantId).toBeNull();
    expect(() => decode('websocket', false, body, 'bad')).toThrow();
    expect(() => decode('websocket', false, Buffer.from('{"messageType":"x","userId":1.2}'))).toThrow();
  });
  it('缺少的字段都是 null，照常投递（WebSocketPushMessage、SseMessage 的字段没有必填）', () => {
    const body = Buffer.from('{"userType":2,"userId":1,"timestamp":null}');
    expect(decode('websocket', false, body)).toEqual({
      sessionId: null, userType: 2, userId: 1n, messageType: null, messageContent: null, eventId: null, tenantId: null, timestamp: null,
    });
    expect(encodeMessage(decode('sse', false, body) as SseMessage)).toBe(
      'event:message\ndata:{"type":null,"content":null,"eventId":null,"timestamp":null}\n\n',
    );
  });
  it('会话编号为空串时同没有（StrUtil.isNotEmpty）', () => {
    expect(decode('websocket', false, Buffer.from('{"sessionId":"","userType":2}')).sessionId).toBe('');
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
