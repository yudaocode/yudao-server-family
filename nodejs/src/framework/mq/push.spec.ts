import { describe, expect, it } from 'vitest';
import { decode, encode } from './push.js';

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
});
