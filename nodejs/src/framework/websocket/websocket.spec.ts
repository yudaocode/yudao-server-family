import type { IncomingMessage } from 'node:http';

import { describe, expect, it } from 'vitest';
import type { WebSocket } from 'ws';

import type { ConnectionCredential, ConnectionUser } from '../security/connection-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { handshakeFailure } from './websocket-hub.js';
import { WebSocketMessageSender } from './websocket-sender.js';
import {
  CLOSE_SESSION_NOT_RELIABLE,
  CLOSE_SESSION_NOT_RELIABLE_REASON,
  SEND_BUFFER_LIMIT,
  WebSocketSession,
  WebSocketSessionManager,
} from './websocket-session.js';

function user(id: bigint, tenantId = 1n, userType = 2): ConnectionUser {
  return { id, userType, tenantId, expiresTime: new Date(Date.now() + 3_600_000) };
}

const validBackend = (owner: ConnectionUser): ConnectionCredential => ({
  token: 't',
  backend: { checkAccessToken: () => Promise.resolve(owner) } as unknown as SecurityBackend,
});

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

function wsSession(id: string, owner: ConnectionUser, clientId: string | null = null): { session: WebSocketSession; socket: FakeSocket } {
  const socket = new FakeSocket();
  const session = new WebSocketSession(id, socket as unknown as WebSocket, owner, validBackend(owner), clientId);
  return { session, socket };
}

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

  it('发送：信封为 {type, content}；指定会话也按租户过滤；已关闭的会话跳过', async () => {
    const manager = new WebSocketSessionManager();
    const mine = wsSession('a', user(1n, 1n));
    const foreign = wsSession('b', user(2n, 2n));
    const closed = wsSession('c', user(3n, 1n));
    closed.socket.readyState = 3;
    for (const { session } of [mine, foreign, closed]) {
      manager.addSession(session);
    }
    const sender = new WebSocketMessageSender(manager);
    const eventId = await sender.sendObject({ tenantId: 1n, userType: 2 }, 'notice-push', { id: 1n, title: 't' });
    expect(eventId).toMatch(/^[0-9a-f]{32}$/);
    expect(mine.socket.sent).toEqual(['{"type":"notice-push","content":"{\\"id\\":1,\\"title\\":\\"t\\"}"}']);
    expect(foreign.socket.sent).toEqual([]);
    expect(closed.socket.sent).toEqual([]);
    await sender.send({ tenantId: 1n, sessionId: 'b' }, 'x', null);
    expect(foreign.socket.sent).toEqual([]);
    await sender.send({ tenantId: null, sessionId: 'b' }, 'x', null);
    expect(foreign.socket.sent).toEqual(['{"type":"x","content":null}']);
    await sender.send({ tenantId: 2n, userType: 2, userId: 1n }, 'x', 'y');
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
