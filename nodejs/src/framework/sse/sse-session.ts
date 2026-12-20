/**
 * SSE 连接与连接管理（SseConnection、SseEmitterSessionManager）。
 *
 * 写出模型与 Java 不同：Java 的 SseEmitter#send 阻塞写套接字，同一连接用发送锁串行，等锁超过发送超时跳过本条并记一次
 * 失败；Node 的写出不阻塞，数据先进响应的写缓冲。这里把「上一次写出被背压挡住（写缓冲满）已超过发送超时」或「写缓冲
 * 超过上限」视为等锁超时：跳过本条、记一次失败；能写入时清零。写出失败、连接已结束按 FAILED。
 */
import type { Response } from 'express';

import { fastSimpleUuid } from '../common/util/id/uuid.js';
import { getLogger } from '../config/logger.js';
import type { ConnectionCredential, ConnectionUser } from '../security/connection-user.js';
import { encodeClose } from './sse-encoder.js';
import { type SseCloseReason, SseCloseReason as Reasons } from './enums/sse-close-reason.js';

const logger = getLogger('sse');

/** 连接编号的前缀，用于和 WebSocket 的会话编号区分。 */
export const CONNECTION_ID_PREFIX = 'sse:';
/** 写缓冲的上限：超过时跳过本条（慢客户端）。 */
export const SSE_BUFFER_LIMIT = 1024 * 1024;

export type SendResult = 'SUCCESS' | 'SKIPPED' | 'FAILED';

export class SseConnection {
  readonly connectionId = `${CONNECTION_ID_PREFIX}${fastSimpleUuid()}`;
  readonly createTime = Date.now();
  /** 最近一次写出成功的时间（毫秒）。 */
  lastActiveTime = this.createTime;
  private failures = 0;
  private closed = false;
  /** 写出被背压挡住的开始时间，能继续写时清除。 */
  private blockedSince: number | null = null;
  /** 服务端主动关闭时的处理，由连接管理器设置。 */
  closeHandler: ((reason: SseCloseReason) => void) | null = null;
  private timeoutTimer: NodeJS.Timeout | null = null;

  constructor(
    readonly response: Response,
    readonly user: ConnectionUser,
    /** 合法的 clientId；没有时为 null（空串按没有）。 */
    readonly clientId: string | null,
    readonly credential: ConnectionCredential,
    private readonly sendTimeoutMs: number,
  ) {
    response.on('drain', () => {
      this.blockedSince = null;
    });
  }

  get userKey(): string {
    return buildUserKey(this.user.tenantId, this.user.userType, this.user.id);
  }

  get tenantId(): bigint {
    return this.user.tenantId;
  }

  get sendFailures(): number {
    return this.failures;
  }

  get isClosed(): boolean {
    return this.closed;
  }

  private get writable(): boolean {
    return !this.response.destroyed && !this.response.writableEnded;
  }

  /** 写出一个事件帧。 */
  send(frame: string, now = Date.now()): SendResult {
    if (this.closed || !this.writable) {
      return 'FAILED';
    }
    const blocked = this.blockedSince !== null && now - this.blockedSince >= this.sendTimeoutMs;
    if (blocked || this.response.writableLength > SSE_BUFFER_LIMIT) {
      this.failures++;
      return 'SKIPPED';
    }
    try {
      if (!this.response.write(frame) && this.blockedSince === null) {
        this.blockedSince = now;
      }
    } catch (error) {
      logger.debug({ err: error, connection: this.connectionId }, 'SSE 发送失败');
      return 'FAILED';
    }
    this.lastActiveTime = now;
    this.failures = 0;
    return 'SUCCESS';
  }

  /** 写出最后一个事件（close 事件）并结束响应；写缓冲已满时不再写最后一个事件，直接结束。调用前先 markClosed。 */
  closeWithLastEvent(frame: string): void {
    if (this.writable) {
      if (this.blockedSince === null && this.response.writableLength <= SSE_BUFFER_LIMIT) {
        this.response.write(frame);
      }
      this.response.end();
    }
    this.clearTimeout();
  }

  /** 直接结束响应，不发 close 事件（SseEmitter#complete）。 */
  complete(): void {
    if (this.writable) {
      this.response.end();
    }
    this.clearTimeout();
  }

  /** 标记为已关闭；返回是否首次标记。 */
  markClosed(): boolean {
    if (this.closed) {
      return false;
    }
    this.closed = true;
    return true;
  }

  /** 服务端主动关闭连接。 */
  close(reason: SseCloseReason): void {
    this.closeHandler?.(reason);
  }

  /** 连接超时（SseEmitter 的 timeout）：到期调用 onTimeout。 */
  startTimeout(timeoutMs: number, onTimeout: () => void): void {
    this.timeoutTimer = setTimeout(onTimeout, timeoutMs);
    this.timeoutTimer.unref();
  }

  private clearTimeout(): void {
    if (this.timeoutTimer !== null) {
      clearTimeout(this.timeoutTimer);
      this.timeoutTimer = null;
    }
  }
}

/** 用户标识 `tenantId:userType:userId`。 */
export function buildUserKey(tenantId: bigint | null, userType: number, userId: bigint): string {
  return `${tenantId ?? 0n}:${userType}:${userId}`;
}

/**
 * SseEmitterSessionManager：connectionId → 连接、用户标识 → connectionId 集合两个索引；同一用户、同一 clientId 的新连接
 * 替换旧连接；移除幂等。Node 单线程，Java 的索引锁不需要。
 */
export class SseSessionManager {
  private readonly connections = new Map<string, SseConnection>();
  private readonly userConnectionIds = new Map<string, Set<string>>();
  private stopped = false;

  get isShutdown(): boolean {
    return this.stopped;
  }

  /** 注册连接；已停机或连接已关闭时返回 false。同一用户、同一 clientId 的旧连接先移出索引，再发 close REPLACED。 */
  register(connection: SseConnection): boolean {
    if (this.stopped || connection.isClosed) {
      return false;
    }
    connection.closeHandler = (reason) => this.close(connection, reason);
    const replaced =
      connection.clientId === null
        ? undefined
        : this.userConnections(connection.userKey).find((item) => item.clientId === connection.clientId);
    if (replaced !== undefined) {
      this.removeIndex(replaced);
    }
    this.connections.set(connection.connectionId, connection);
    let ids = this.userConnectionIds.get(connection.userKey);
    if (ids === undefined) {
      ids = new Set();
      this.userConnectionIds.set(connection.userKey, ids);
    }
    ids.add(connection.connectionId);
    if (replaced !== undefined) {
      this.close(replaced, Reasons.REPLACED);
    }
    return true;
  }

  /** 移除连接，幂等。 */
  remove(connection: SseConnection): void {
    this.removeIndex(connection);
  }

  /** 服务端主动关闭：先发 close 事件，再结束响应，最后移除。 */
  close(connection: SseConnection, reason: SseCloseReason): void {
    if (!connection.markClosed()) {
      this.remove(connection);
      return;
    }
    try {
      connection.closeWithLastEvent(encodeClose(reason));
    } catch (error) {
      logger.debug({ err: error, connection: connection.connectionId, reason: reason.name }, 'SSE 连接关闭异常');
    } finally {
      this.remove(connection);
    }
    logger.info({ connection: connection.connectionId, user: connection.userKey, reason: reason.name }, 'SSE 连接已关闭');
  }

  /** 连接已不可用（写出失败、慢客户端、超时）：直接结束并移除，不发 close 事件。 */
  abort(connection: SseConnection): void {
    if (connection.markClosed()) {
      try {
        connection.complete();
      } catch (error) {
        logger.debug({ err: error, connection: connection.connectionId }, 'SSE 连接结束异常');
      }
    }
    this.remove(connection);
  }

  /** 停机：拒绝新连接，向全部连接发 close SHUTDOWN 后结束。 */
  shutdown(): void {
    this.stopped = true;
    const list = [...this.connections.values()];
    for (const connection of list) {
      this.close(connection, Reasons.SHUTDOWN);
    }
    if (list.length > 0) {
      logger.info({ count: list.length }, '已关闭 SSE 连接');
    }
  }

  getConnection(connectionId: string | null): SseConnection | null {
    return connectionId === null ? null : (this.connections.get(connectionId) ?? null);
  }

  /** 指定用户的连接；tenantId 为 null 时匹配所有租户。 */
  getConnectionsByUser(tenantId: bigint | null, userType: number, userId: bigint): SseConnection[] {
    if (tenantId !== null) {
      return this.userConnections(buildUserKey(tenantId, userType, userId));
    }
    return this.filter(null, userType, userId);
  }

  /** 指定用户类型的连接；tenantId 为 null 时匹配所有租户（系统级广播）。 */
  getConnectionsByUserType(tenantId: bigint | null, userType: number): SseConnection[] {
    return this.filter(tenantId, userType, null);
  }

  all(): SseConnection[] {
    return [...this.connections.values()];
  }

  private userConnections(userKey: string): SseConnection[] {
    const result: SseConnection[] = [];
    for (const id of this.userConnectionIds.get(userKey) ?? []) {
      const connection = this.connections.get(id);
      if (connection !== undefined) {
        result.push(connection);
      }
    }
    return result;
  }

  private filter(tenantId: bigint | null, userType: number, userId: bigint | null): SseConnection[] {
    return [...this.connections.values()].filter(
      (connection) =>
        (tenantId === null || connection.tenantId === tenantId) &&
        connection.user.userType === userType &&
        (userId === null || connection.user.id === userId),
    );
  }

  private removeIndex(connection: SseConnection): void {
    if (this.connections.get(connection.connectionId) === connection) {
      this.connections.delete(connection.connectionId);
    }
    const ids = this.userConnectionIds.get(connection.userKey);
    if (ids === undefined) {
      return;
    }
    ids.delete(connection.connectionId);
    if (ids.size === 0) {
      this.userConnectionIds.delete(connection.userKey);
    }
  }
}
