/**
 * WebSocket 会话与会话管理（WebSocketSessionManagerImpl、WebSocketFrameworkUtils、ConcurrentWebSocketSessionDecorator）。
 */
import { WebSocket } from 'ws';

import { getLogger } from '../config/logger.js';
import type { ConnectionCredential, ConnectionUser } from '../security/connection-user.js';

const logger = getLogger('websocket');

/**
 * ConcurrentWebSocketSessionDecorator 的缓冲上限 100 KB（WebSocketSessionHandlerDecorator.BUFFER_SIZE_LIMIT）：
 * 待写出的数据超过它时终止会话。
 */
export const SEND_BUFFER_LIMIT = 1024 * 100;
/**
 * 超限时的关闭状态 CloseStatus.SESSION_NOT_RELIABLE（spring-websocket 6.2.19：4500 与下面的原因）。
 * Java 超限时抛出 SessionLimitExceededException，中断本次群发的其余会话并上抛，会话保持打开但不再发送；
 * Node 改为直接以该状态关闭超限会话并继续发送其余会话。
 */
export const CLOSE_SESSION_NOT_RELIABLE = 4500;
export const CLOSE_SESSION_NOT_RELIABLE_REASON = 'Failed to send message within the configured send limit';

export class WebSocketSession {
  /** 已开始关闭：之后收到的消息不再处理、不再发送。 */
  private closing = false;

  constructor(
    /** 会话编号：按 Tomcat 的方式从 0 递增、十六进制，只用于日志与按会话发送。 */
    readonly id: string,
    readonly socket: WebSocket,
    readonly user: ConnectionUser,
    readonly credential: ConnectionCredential,
    /** 合法的 clientId，没有或不合法时为 null。 */
    readonly clientId: string | null,
  ) {}

  get isOpen(): boolean {
    return !this.closing && this.socket.readyState === WebSocket.OPEN;
  }

  get isClosing(): boolean {
    return this.closing;
  }

  /**
   * 发送文本帧。待写出的数据已超过缓冲上限时终止会话（SESSION_NOT_RELIABLE）并返回 false；会话已关闭时返回 false。
   * 写出是异步的，写出失败由 ws 关闭连接，会话在 close 事件里移除。
   */
  sendText(text: string): boolean {
    if (!this.isOpen) {
      return false;
    }
    // Java 只在另一次发送进行中时把消息放进缓冲并检查上限，空闲连接上单条超过上限的消息照常发送；
    // 这里以 ws 尚未写出的数据近似「另一次发送进行中」。
    const buffered = this.socket.bufferedAmount;
    if (buffered > 0 && buffered + Buffer.byteLength(text) > SEND_BUFFER_LIMIT) {
      logger.warn({ session: this.id, buffered: this.socket.bufferedAmount }, 'WebSocket 发送缓冲超过上限，关闭会话');
      this.close(CLOSE_SESSION_NOT_RELIABLE, CLOSE_SESSION_NOT_RELIABLE_REASON);
      return false;
    }
    this.socket.send(text);
    return true;
  }

  /** 以关闭码与原因关闭；重复调用只生效一次。 */
  close(code: number, reason: string): void {
    if (this.closing) {
      return;
    }
    this.closing = true;
    try {
      this.socket.close(code, reason);
    } catch (error) {
      logger.warn({ err: error, session: this.id }, 'WebSocket 会话关闭失败');
      this.socket.terminate();
    }
  }
}

/** WebSocketSessionManagerImpl：会话编号索引与「用户类型 → 用户编号 → 会话列表」索引。 */
export class WebSocketSessionManager {
  private readonly idSessions = new Map<string, WebSocketSession>();
  private readonly userSessions = new Map<number, Map<bigint, WebSocketSession[]>>();

  addSession(session: WebSocketSession): void {
    this.idSessions.set(session.id, session);
    let byUser = this.userSessions.get(session.user.userType);
    if (byUser === undefined) {
      byUser = new Map();
      this.userSessions.set(session.user.userType, byUser);
    }
    const list = byUser.get(session.user.id);
    if (list === undefined) {
      byUser.set(session.user.id, [session]);
    } else {
      list.push(session);
    }
  }

  /** 幂等：重复移除安全。 */
  removeSession(session: WebSocketSession): void {
    if (this.idSessions.get(session.id) === session) {
      this.idSessions.delete(session.id);
    }
    const byUser = this.userSessions.get(session.user.userType);
    const list = byUser?.get(session.user.id);
    if (byUser === undefined || list === undefined) {
      return;
    }
    const rest = list.filter((item) => item.id !== session.id);
    if (rest.length === 0) {
      byUser.delete(session.user.id);
    } else {
      byUser.set(session.user.id, rest);
    }
  }

  getSession(id: string): WebSocketSession | null {
    return this.idSessions.get(id) ?? null;
  }

  /**
   * getSessionList(userType)：tenantId 不为 null 时只取该租户的用户（Java 比较每个用户的第一个会话的租户）。
   */
  getSessionsByUserType(userType: number, tenantId: bigint | null): WebSocketSession[] {
    const byUser = this.userSessions.get(userType);
    if (byUser === undefined) {
      return [];
    }
    const result: WebSocketSession[] = [];
    for (const sessions of byUser.values()) {
      const first = sessions[0];
      if (first === undefined) {
        continue;
      }
      if (tenantId !== null && first.user.tenantId !== tenantId) {
        continue;
      }
      result.push(...sessions);
    }
    return result;
  }

  /** getSessionList(userType, userId)。 */
  getSessionsByUser(userType: number, userId: bigint): WebSocketSession[] {
    return [...(this.userSessions.get(userType)?.get(userId) ?? [])];
  }

  all(): WebSocketSession[] {
    return [...this.idSessions.values()];
  }
}
