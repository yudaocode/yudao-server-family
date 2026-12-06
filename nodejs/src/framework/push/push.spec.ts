import { EventEmitter } from 'node:events';
import type { IncomingMessage } from 'node:http';

import type { Response } from 'express';
import { describe, expect, it, vi } from 'vitest';
import type { WebSocket } from 'ws';

import { exception, GlobalErrorCodes, ServiceException } from '../exception/service-exception.js';
import type { LoginUser } from '../security/login-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { isValidClientId, type PushCredential, type PushUser, recheckCredential } from './push-common.js';
import { encodeClose, encodeConnected, encodeHeartbeat, encodeMessage, SseCloseReason } from './sse-encoder.js';
import { SseHub, type SseOptions } from './sse-hub.js';
import { SSE_BUFFER_LIMIT, SseConnection, SseSessionManager } from './sse-session.js';
import { handshakeFailure } from './websocket-hub.js';
import { WebSocketMessageSender } from './websocket-sender.js';
import {
  CLOSE_SESSION_NOT_RELIABLE,
  CLOSE_SESSION_NOT_RELIABLE_REASON,
  SEND_BUFFER_LIMIT,
  WebSocketSession,
  WebSocketSessionManager,
} from './websocket-session.js';

const FAR_FUTURE = new Date(Date.now() + 3_600_000);

function user(id: bigint, tenantId = 1n, userType = 2, expiresTime = FAR_FUTURE): PushUser {
  return { id, userType, tenantId, expiresTime };
}

function backend(check: (token: string) => Promise<PushUser>): SecurityBackend {
  return { checkAccessToken: check } as unknown as SecurityBackend;
}

const validBackend = (owner: PushUser): PushCredential => ({ token: 't', backend: backend(() => Promise.resolve(owner)) });

class FakeSocket {
  readyState = 1;
  bufferedAmount = 0;
  readonly sent: string[] = [];
  readonly closes: Array<[number, string]> = [];
  readonly CLOSED = 3;
  send(text: string): void {
    this.sent.push(text);
  }
  close(code: number, reason: string): void {
    this.closes.push([code, reason]);
    this.readyState = 2;
  }
  terminate(): void {
    this.readyState = 3;
  }
}

function wsSession(id: string, owner: PushUser, clientId: string | null = null): { session: WebSocketSession; socket: FakeSocket } {
  const socket = new FakeSocket();
  const session = new WebSocketSession(id, socket as unknown as WebSocket, owner, validBackend(owner), clientId);
  return { session, socket };
}

class FakeResponse extends EventEmitter {
  destroyed = false;
  writableEnded = false;
  writableLength = 0;
  writeResult = true;
  readonly chunks: string[] = [];
  write(chunk: string): boolean {
    this.chunks.push(chunk);
    return this.writeResult;
  }
  end(): void {
    this.writableEnded = true;
  }
}

const sseOptions: SseOptions = {
  heartbeatIntervalMs: 1000,
  emitterTimeoutMs: 60_000,
  retryIntervalMs: 5000,
  sendTimeoutMs: 3000,
  maxSendFailures: 3,
};

function sseConnection(owner: PushUser, clientId: string | null = null, credential = validBackend(owner)) {
  const response = new FakeResponse();
  const connection = new SseConnection(response as unknown as Response, owner, clientId, credential, sseOptions.sendTimeoutMs);
  return { connection, response };
}

describe('push-common', () => {
  it('clientId 只接受 1-64 位字母、数字、下划线与中划线', () => {
    expect(isValidClientId('a-B_9')).toBe(true);
    expect(isValidClientId('x'.repeat(64))).toBe(true);
    for (const bad of [null, '', 'x'.repeat(65), 'a b', 'a.b', '中文', 'a\n']) {
      expect(isValidClientId(bad), String(bad)).toBe(false);
    }
  });

  it('凭据复核：同一用户有效；业务异常与换了用户失效；其它错误未知', async () => {
    const owner = user(1n);
    expect(await recheckCredential(owner, validBackend(owner))).toBe('valid');
    expect(await recheckCredential(owner, validBackend(user(2n)))).toBe('invalid');
    expect(await recheckCredential(owner, validBackend(user(1n, 2n)))).toBe('invalid');
    expect(await recheckCredential(owner, { token: 't', backend: backend(() => Promise.reject(exception(GlobalErrorCodes.UNAUTHORIZED))) })).toBe(
      'invalid',
    );
    expect(await recheckCredential(owner, { token: 't', backend: backend(() => Promise.reject(new Error('redis down'))) })).toBe('unknown');
    expect(exception(GlobalErrorCodes.UNAUTHORIZED)).toBeInstanceOf(ServiceException);
  });
});

describe('WebSocket 会话与发送', () => {
  it('缓冲：空闲连接上单条超过上限照常发送；已有待写出数据且加上本条超过上限时以 4500 关闭', () => {
    const { session, socket } = wsSession('0', user(1n));
    const big = 'x'.repeat(SEND_BUFFER_LIMIT + 1);
    expect(session.sendText(big)).toBe(true);
    socket.bufferedAmount = 10;
    expect(session.sendText('x'.repeat(SEND_BUFFER_LIMIT - 10))).toBe(true);
    expect(session.sendText('x'.repeat(SEND_BUFFER_LIMIT - 9))).toBe(false);
    expect(socket.closes).toEqual([[CLOSE_SESSION_NOT_RELIABLE, CLOSE_SESSION_NOT_RELIABLE_REASON]]);
    expect(session.sendText('y')).toBe(false);
    session.close(1000, '');
    expect(socket.closes).toHaveLength(1);
  });

  it('按用户类型取会话时以每个用户第一个会话的租户过滤；移除幂等', () => {
    const manager = new WebSocketSessionManager();
    const a = wsSession('0', user(1n, 1n)).session;
    const b = wsSession('1', user(2n, 2n)).session;
    const c = wsSession('2', user(1n, 1n)).session;
    const other = wsSession('3', user(9n, 1n, 1)).session;
    for (const session of [a, b, c, other]) {
      manager.addSession(session);
    }
    expect(manager.getSessionsByUserType(2, 1n).map((s) => s.id)).toEqual(['0', '2']);
    expect(manager.getSessionsByUserType(2, null).map((s) => s.id)).toEqual(['0', '2', '1']);
    expect(manager.getSessionsByUser(2, 1n).map((s) => s.id)).toEqual(['0', '2']);
    manager.removeSession(a);
    manager.removeSession(a);
    expect(manager.getSessionsByUser(2, 1n).map((s) => s.id)).toEqual(['2']);
    expect(manager.getSession('0')).toBeNull();
    manager.removeSession(c);
    expect(manager.getSessionsByUserType(2, null).map((s) => s.id)).toEqual(['1']);
  });

  it('发送：信封为 {type, content}；指定会话也按租户过滤；已关闭的会话跳过', () => {
    const manager = new WebSocketSessionManager();
    const mine = wsSession('a', user(1n, 1n));
    const foreign = wsSession('b', user(2n, 2n));
    const closed = wsSession('c', user(3n, 1n));
    closed.socket.readyState = 3;
    for (const { session } of [mine, foreign, closed]) {
      manager.addSession(session);
    }
    const sender = new WebSocketMessageSender(manager);
    const eventId = sender.sendObject({ tenantId: 1n, userType: 2 }, 'notice-push', { id: 1n, title: 't' });
    expect(eventId).toMatch(/^[0-9a-f]{32}$/);
    expect(mine.socket.sent).toEqual(['{"type":"notice-push","content":"{\\"id\\":1,\\"title\\":\\"t\\"}"}']);
    expect(foreign.socket.sent).toEqual([]);
    expect(closed.socket.sent).toEqual([]);
    sender.send({ tenantId: 1n, sessionId: 'b' }, 'x', null);
    expect(foreign.socket.sent).toEqual([]);
    sender.send({ tenantId: null, sessionId: 'b' }, 'x', null);
    expect(foreign.socket.sent).toEqual(['{"type":"x","content":null}']);
    sender.send({ tenantId: 2n, userType: 2, userId: 1n }, 'x', 'y');
    expect(mine.socket.sent).toHaveLength(1);
  });
});

describe('WebSocket 握手校验（AbstractHandshakeHandler#doHandshake 的顺序）', () => {
  const request = (method: string, headers: Record<string, string>) => ({ method, headers }) as unknown as IncomingMessage;
  const good = { upgrade: 'websocket', connection: 'Upgrade', 'sec-websocket-key': 'k', 'sec-websocket-version': '13' };

  it('逐项失败的状态码、正文与响应头', () => {
    expect(handshakeFailure(request('GET', good))).toBeNull();
    expect(handshakeFailure(request('GET', { ...good, upgrade: 'WebSocket', connection: 'keep-alive, upgrade' }))).toBeNull();
    expect(handshakeFailure(request('POST', good))).toEqual({ status: 405, body: '', headers: [['Allow', 'GET,CONNECT']] });
    expect(handshakeFailure(request('GET', { ...good, upgrade: 'h2c' }))).toMatchObject({ status: 400, body: 'Can "Upgrade" only to "WebSocket".' });
    expect(handshakeFailure(request('GET', { ...good, connection: 'UPGRADE' }))).toMatchObject({
      status: 400,
      body: '"Connection" must be "upgrade".',
    });
    const noKey = { upgrade: 'websocket', connection: 'Upgrade', 'sec-websocket-version': '13' };
    expect(handshakeFailure(request('GET', noKey))).toEqual({ status: 400, body: '', headers: [] });
    expect(handshakeFailure(request('GET', { ...good, 'sec-websocket-version': '8' }))).toEqual({
      status: 426,
      body: '',
      headers: [['Sec-WebSocket-Version', '13']],
    });
    // 方法先于 Upgrade 判断
    expect(handshakeFailure(request('PUT', {}))?.status).toBe(405);
  });
});

describe('SSE 事件帧', () => {
  it('业务事件、connected、close 与心跳', () => {
    const message = {
      connectionId: null,
      userType: 2,
      userId: 1n,
      messageType: 'notice\r\n-push',
      messageContent: '{"a":"x\\ny"}',
      eventId: 'e1',
      tenantId: 1n,
      timestamp: 7,
    };
    expect(encodeMessage(message)).toBe('event:notice-push\nid:e1\ndata:{"type":"notice\\r\\n-push","content":"{\\"a\\":\\"x\\\\ny\\"}","eventId":"e1","timestamp":7}\n\n');
    expect(encodeMessage({ ...message, messageType: ' ', eventId: '' })).toMatch(/^event:message\ndata:/);
    expect(encodeConnected('sse:1', 25_000, 5000, 9)).toBe(
      'retry:5000\nevent:connected\ndata:{"connectionId":"sse:1","heartbeatInterval":25000,"retryInterval":5000,"serverTime":9}\n\n',
    );
    expect(encodeClose(SseCloseReason.SHUTDOWN)).toBe(
      'event:close\ndata:{"reason":"SHUTDOWN","reconnect":true,"message":"服务端停机，请重连其它节点"}\n\n',
    );
    expect(encodeHeartbeat(12)).toBe(':ping 12\n\n');
  });
});

describe('SSE 连接与管理', () => {
  it('写出受阻超过发送超时或写缓冲超过上限时跳过，能写时清零；已结束时失败', () => {
    const { connection, response } = sseConnection(user(1n));
    response.writeResult = false;
    expect(connection.send('a', 1000)).toBe('SUCCESS');
    expect(connection.send('b', 3999)).toBe('SUCCESS');
    expect(connection.send('c', 4000)).toBe('SKIPPED');
    expect(connection.sendFailures).toBe(1);
    response.emit('drain');
    response.writeResult = true;
    expect(connection.send('d', 4001)).toBe('SUCCESS');
    expect(connection.sendFailures).toBe(0);
    response.writableLength = SSE_BUFFER_LIMIT + 1;
    expect(connection.send('e', 4002)).toBe('SKIPPED');
    response.writableLength = 0;
    response.writableEnded = true;
    expect(connection.send('f', 4003)).toBe('FAILED');
    expect(response.chunks).toEqual(['a', 'b', 'd']);
  });

  it('同一用户同一 clientId 的新连接替换旧连接，旧连接收到 close REPLACED', () => {
    const manager = new SseSessionManager();
    const owner = user(1n);
    const old = sseConnection(owner, 'tab');
    const other = sseConnection(owner, 'tab2');
    const next = sseConnection(owner, 'tab');
    expect(manager.register(old.connection)).toBe(true);
    expect(manager.register(other.connection)).toBe(true);
    expect(manager.register(next.connection)).toBe(true);
    expect(old.response.chunks).toEqual([encodeClose(SseCloseReason.REPLACED)]);
    expect(old.response.writableEnded).toBe(true);
    expect(manager.getConnectionsByUser(1n, 2, 1n).map((c) => c.connectionId)).toEqual([other.connection.connectionId, next.connection.connectionId]);
    expect(manager.getConnection(old.connection.connectionId)).toBeNull();
    manager.shutdown();
    expect(manager.isShutdown).toBe(true);
    expect(manager.all()).toEqual([]);
    expect(next.response.chunks.at(-1)).toBe(encodeClose(SseCloseReason.SHUTDOWN));
    expect(manager.register(sseConnection(owner).connection)).toBe(false);
  });

  it('只能关闭自己的连接；投递按租户过滤；跳过累计到上限后移除', () => {
    const manager = new SseSessionManager();
    const hub = new SseHub(manager, sseOptions);
    const mine = sseConnection(user(1n, 1n));
    const foreign = sseConnection(user(1n, 2n));
    manager.register(mine.connection);
    manager.register(foreign.connection);
    const login = (id: bigint, tenantId: bigint) => ({ id, tenantId, userType: 2 }) as unknown as LoginUser;
    expect(hub.closeConnection(login(1n, 1n), 'sse:none')).toBe(false);
    expect(() => hub.closeConnection(login(1n, 1n), foreign.connection.connectionId)).toThrow(ServiceException);
    hub.send({ tenantId: 1n, connectionId: foreign.connection.connectionId }, 'x', null);
    expect(foreign.response.chunks).toEqual([]);
    hub.send({ tenantId: 1n, userType: 2 }, 'x', '"v"');
    expect(mine.response.chunks).toHaveLength(1);
    expect(foreign.response.chunks).toEqual([]);
    hub.send({ tenantId: null, userType: 2, userId: 1n }, 'x', null);
    expect(foreign.response.chunks).toHaveLength(1);

    foreign.response.writableLength = SSE_BUFFER_LIMIT + 1;
    for (let i = 0; i < sseOptions.maxSendFailures; i++) {
      hub.send({ tenantId: 2n, userType: 2 }, 'x', null);
    }
    expect(manager.getConnection(foreign.connection.connectionId)).toBeNull();
    expect(foreign.response.writableEnded).toBe(true);

    expect(hub.closeConnection(login(1n, 1n), mine.connection.connectionId)).toBe(true);
    expect(mine.response.chunks.at(-1)).toBe(encodeClose(SseCloseReason.CLIENT_CLOSE));
    expect(manager.all()).toEqual([]);
  });

  it('心跳：令牌过期发 TOKEN_INVALID，僵尸连接直接结束，其余写心跳后复核凭据', async () => {
    vi.useFakeTimers({ now: 100_000 });
    try {
      const manager = new SseSessionManager();
      const hub = new SseHub(manager, sseOptions);
      const expired = sseConnection(user(1n, 1n, 2, new Date(50_000)));
      const zombie = sseConnection(user(2n));
      zombie.connection.lastActiveTime = 100_000 - 3001;
      const loggedOut = sseConnection(user(3n), null, {
        token: 't',
        backend: backend(() => Promise.reject(exception(GlobalErrorCodes.UNAUTHORIZED))),
      });
      const flaky = sseConnection(user(4n), null, { token: 't', backend: backend(() => Promise.reject(new Error('down'))) });
      const healthy = sseConnection(user(5n));
      for (const item of [expired, zombie, loggedOut, flaky, healthy]) {
        manager.register(item.connection);
      }
      await hub.heartbeat();
      expect(expired.response.chunks).toEqual([encodeClose(SseCloseReason.TOKEN_INVALID)]);
      expect(zombie.response.chunks).toEqual([]);
      expect(zombie.response.writableEnded).toBe(true);
      expect(loggedOut.response.chunks).toEqual([encodeHeartbeat(100_000), encodeClose(SseCloseReason.TOKEN_INVALID)]);
      expect(flaky.response.chunks).toEqual([encodeHeartbeat(100_000)]);
      expect(healthy.response.chunks).toEqual([encodeHeartbeat(100_000)]);
      expect(manager.all().map((c) => c.connectionId)).toEqual([flaky.connection.connectionId, healthy.connection.connectionId]);
    } finally {
      vi.useRealTimers();
    }
  });
});
