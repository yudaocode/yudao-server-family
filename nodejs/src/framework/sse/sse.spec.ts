import { EventEmitter } from 'node:events';

import type { Request, Response } from 'express';
import { describe, expect, it, vi } from 'vitest';

import { exception, GlobalErrorCodes, ServiceException } from '../common/exception/service-exception.js';
import type { ConnectionCredential, ConnectionUser } from '../security/connection-user.js';
import type { LoginUser } from '../security/login-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { initRequestState } from '../web/request-state.js';
import { encodeClose, encodeConnected, encodeHeartbeat, encodeMessage } from './sse-encoder.js';
import { SseCloseReason } from './enums/sse-close-reason.js';
import { SseHub, type SseOptions } from './sse-hub.js';
import { SSE_BUFFER_LIMIT, SseConnection, SseSessionManager } from './sse-session.js';

const FAR_FUTURE = new Date(Date.now() + 3_600_000);

function user(id: bigint, tenantId = 1n, userType = 2, expiresTime = FAR_FUTURE): ConnectionUser {
  return { id, userType, tenantId, expiresTime };
}

function backend(check: (token: string) => Promise<ConnectionUser>): SecurityBackend {
  return { checkAccessToken: check } as unknown as SecurityBackend;
}

const validBackend = (owner: ConnectionUser): ConnectionCredential => ({ token: 't', backend: backend(() => Promise.resolve(owner)) });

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

function sseConnection(owner: ConnectionUser, clientId: string | null = null, credential = validBackend(owner)) {
  const response = new FakeResponse();
  const connection = new SseConnection(response as unknown as Response, owner, clientId, credential, sseOptions.sendTimeoutMs);
  return { connection, response };
}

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

  it('写不出 connected 首帧（客户端已断开）时不注册连接', () => {
    const manager = new SseSessionManager();
    const hub = new SseHub(manager, sseOptions);
    const connect = (destroyed: boolean) => {
      const request = { headers: {}, method: 'GET', originalUrl: '/infra/sse/connect', httpVersionMajor: 1 } as unknown as Request;
      initRequestState(request, {
        tenantId: 1n, tenantIgnore: false, loginUser: { ...user(1n), scopes: [] } as unknown as LoginUser,
        backend: backend(() => Promise.resolve(user(1n))), pendingPermissions: null, body: null, formParams: null,
      });
      hub.connect(request, Object.assign(new FakeResponse(), { destroyed, setHeader: () => undefined }) as unknown as Response);
      return manager.all().length;
    };
    expect(connect(true)).toBe(0);
    expect(connect(false)).toBe(1);
    manager.shutdown();
  });

  it('只能关闭自己的连接；投递按租户过滤；跳过累计到上限后移除', async () => {
    const manager = new SseSessionManager();
    const hub = new SseHub(manager, sseOptions);
    const mine = sseConnection(user(1n, 1n));
    const foreign = sseConnection(user(1n, 2n));
    manager.register(mine.connection);
    manager.register(foreign.connection);
    const login = (id: bigint, tenantId: bigint) => ({ id, tenantId, userType: 2 }) as unknown as LoginUser;
    expect(hub.closeConnection(login(1n, 1n), 'sse:none')).toBe(false);
    expect(() => hub.closeConnection(login(1n, 1n), foreign.connection.connectionId)).toThrow(ServiceException);
    await hub.send({ tenantId: 1n, connectionId: foreign.connection.connectionId }, 'x', null);
    expect(foreign.response.chunks).toEqual([]);
    await hub.send({ tenantId: 1n, userType: 2 }, 'x', '"v"');
    expect(mine.response.chunks).toHaveLength(1);
    expect(foreign.response.chunks).toEqual([]);
    await hub.send({ tenantId: null, userType: 2, userId: 1n }, 'x', null);
    expect(foreign.response.chunks).toHaveLength(1);

    foreign.response.writableLength = SSE_BUFFER_LIMIT + 1;
    for (let i = 0; i < sseOptions.maxSendFailures; i++) {
      await hub.send({ tenantId: 2n, userType: 2 }, 'x', null);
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
