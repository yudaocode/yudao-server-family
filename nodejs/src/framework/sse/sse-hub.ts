/**
 * SSE 的连接建立、关闭、发送与心跳（SseController、SseMessageSender + LocalSseMessageSender、SseHeartbeatScheduler）。
 * 控制器在 infra/sse，按 yudao.sse.enable 登记。
 */
import { subscribe, type Bus, type SenderConfig } from '../mq/push.js';
import type { RedisClient } from '../redis/redis.js';
import type { Request, Response } from 'express';

import { exception, GlobalErrorCodes } from '../common/exception/service-exception.js';
import { fastSimpleUuid } from '../common/util/id/uuid.js';
import { getLogger } from '../config/logger.js';
import { connectionUserOf, isValidClientId, recheckCredential } from '../security/connection-user.js';
import type { LoginUser } from '../security/login-user.js';
import { obtainRequestAuthorization } from '../web/http-middleware.js';
import { toJacksonJson } from '../web/json/json-response.js';
import { optionalStringParam } from '../web/binding/params.js';
import { requestState } from '../web/request-state.js';
import { encodeConnected, encodeHeartbeat, encodeMessage, type SseMessage } from './sse-encoder.js';
import { SseCloseReason } from './enums/sse-close-reason.js';
import { SseConnection, type SseSessionManager } from './sse-session.js';

const logger = getLogger('sse');

/** 僵尸连接的判定倍数：超过 N 个心跳周期没有写出成功。 */
const ZOMBIE_HEARTBEAT_TIMES = 3;

/** yudao.sse.*（路径固定 /infra/sse，发送者只有 local）。 */
export interface SseOptions {
  readonly heartbeatIntervalMs: number;
  readonly emitterTimeoutMs: number;
  readonly retryIntervalMs: number;
  readonly sendTimeoutMs: number;
  readonly maxSendFailures: number;
}

/** SSE 接口路径前缀（yudao.sse.path 默认值）。 */
export const SSE_PATH = '/infra/sse';

/** 发送目标：指定连接 → 指定用户 → 指定用户类型。 */
export interface SseTarget {
  /** 消息的租户：不为 null 时只投递该租户的连接；null 为系统级广播。 */
  readonly tenantId: bigint | null;
  readonly connectionId?: string | null;
  readonly userType?: number | null;
  readonly userId?: bigint | null;
}

export class SseHub {
  private heartbeatTimer: NodeJS.Timeout | null = null;
  private stopped = false;

  constructor(
    readonly manager: SseSessionManager,
    readonly options: SseOptions,
  ) {}

  /**
   * GET /infra/sse/connect（守卫已要求登录，未登录时是统一的 401 结果）：用户上下文不完整 401、clientId 不合法 400、
   * 停机中 503，都是空响应体；成功时写出响应头与 connected 首帧并注册。
   */
  connect(request: Request, response: Response): void {
    const state = requestState(request);
    const user = state.loginUser;
    if (user === null) {
      writeEmpty(response, 401);
      return;
    }
    const clientIdParam = optionalStringParam(request, 'clientId');
    if (clientIdParam !== null && clientIdParam !== '' && !isValidClientId(clientIdParam)) {
      writeEmpty(response, 400);
      return;
    }
    if (this.manager.isShutdown) {
      logger.warn({ user: String(user.id) }, 'SSE 连接被拒绝，服务停机中');
      writeEmpty(response, 503);
      return;
    }
    const connection = new SseConnection(
      response,
      connectionUserOf(user),
      clientIdParam === '' ? null : clientIdParam,
      { token: obtainRequestAuthorization(request), backend: state.backend },
      this.options.sendTimeoutMs,
    );
    // 客户端断开：标记关闭并移除（Java 要等下一次写出失败才移除）
    response.on('close', () => {
      connection.markClosed();
      connection.complete();
      this.manager.remove(connection);
    });
    // SseEmitter 超时：直接结束，等待客户端按 retry 重连
    connection.startTimeout(this.options.emitterTimeoutMs, () => {
      logger.debug({ connection: connection.connectionId }, 'SSE 连接超时，等待客户端重连');
      this.manager.abort(connection);
    });
    response.statusCode = 200;
    response.setHeader('Content-Type', 'text/event-stream;charset=UTF-8');
    response.setHeader('Cache-Control', 'no-cache, no-transform');
    response.setHeader('X-Accel-Buffering', 'no');
    if (request.httpVersionMajor === 1) {
      response.setHeader('Connection', 'keep-alive');
    }
    // 同一事件循环里写出首帧再注册，注册之后投递的业务事件都排在 connected 之后
    const connected = encodeConnected(connection.connectionId, this.options.heartbeatIntervalMs, this.options.retryIntervalMs, Date.now());
    if (connection.send(connected) !== 'SUCCESS') {
      // 认证期间客户端已断开，不会再有 close 事件；Java 返回的 503 同样送不到
      connection.markClosed();
      connection.complete();
      return;
    }
    this.manager.register(connection);
    logger.info(
      { connection: connection.connectionId, user: connection.userKey, clientId: connection.clientId, lastEventId: request.headers['last-event-id'] ?? null },
      'SSE 连接已建立',
    );
  }

  /**
   * POST /infra/sse/close：连接不在本节点返回 false；只能关闭自己的连接（租户、用户类型、用户编号都相同），否则 403；
   * 关闭时发 close CLIENT_CLOSE。
   */
  closeConnection(user: LoginUser, connectionId: string): boolean {
    const connection = this.manager.getConnection(connectionId);
    if (connection === null) {
      return false;
    }
    if (connection.user.tenantId !== user.tenantId || connection.user.userType !== user.userType || connection.user.id !== user.id) {
      logger.warn({ user: `${user.tenantId}/${user.userType}/${user.id}`, connection: connectionId }, '尝试关闭他人的 SSE 连接');
      throw exception(GlobalErrorCodes.FORBIDDEN);
    }
    this.manager.close(connection, SseCloseReason.CLIENT_CLOSE);
    return true;
  }

  private bus?: Bus;

  async subscribe(config: SenderConfig, redis: RedisClient): Promise<void> {
    this.bus = await subscribe('sse', config, redis, (m) => {
      this.deliver({ ...m, connectionId: m.connectionId ?? null });
    });
  }

  /** 在途请求仍可能推送，等 HTTP 排空之后再关闭（onModuleDestroy、beforeApplicationShutdown 都早于排空）。 */
  async onApplicationShutdown(): Promise<void> {
    await this.bus?.close();
  }

  /** 发送消息内容（JSON 文本），返回事件编号。 */
  async send(target: SseTarget, messageType: string, messageContent: string | null): Promise<string> {
    const eventId = fastSimpleUuid();
    const message: SseMessage = {
      connectionId: target.connectionId ?? null,
      userType: target.userType ?? null,
      userId: target.userId ?? null,
      messageType,
      messageContent,
      eventId,
      tenantId: target.tenantId,
      timestamp: Date.now(),
    };
    if (this.bus) {
      await this.bus.publish(message);
    } else {
      this.deliver(message);
    }
    return eventId;
  }

  /** sendObject：内容按 Jackson 序列化成 JSON 文本。 */
  sendObject(target: SseTarget, messageType: string, content: unknown): Promise<string> {
    return this.send(target, messageType, toJacksonJson(content));
  }

  /** 投递到本节点的连接：写出失败立即移除；跳过（慢客户端）累计到上限后移除。 */
  deliver(message: SseMessage): void {
    const connections = this.connectionsOf(message);
    if (connections.length === 0) {
      logger.debug({ eventId: message.eventId, messageType: message.messageType }, 'SSE 消息未匹配到连接');
      return;
    }
    const frame = encodeMessage(message);
    for (const connection of connections) {
      const result = connection.send(frame);
      if (result === 'SUCCESS') {
        logger.debug({ connection: connection.connectionId, eventId: message.eventId, messageType: message.messageType }, 'SSE 发送消息成功');
      } else if (result === 'FAILED') {
        logger.warn({ connection: connection.connectionId, eventId: message.eventId }, 'SSE 发送消息失败，移除连接');
        this.manager.abort(connection);
      } else {
        logger.warn(
          { connection: connection.connectionId, eventId: message.eventId, failures: connection.sendFailures },
          'SSE 写出受阻，跳过本条',
        );
        if (connection.sendFailures >= this.options.maxSendFailures) {
          this.manager.abort(connection);
        }
      }
    }
  }

  private connectionsOf(message: SseMessage): SseConnection[] {
    const { tenantId } = message;
    if (message.connectionId !== null && message.connectionId !== '') {
      const connection = this.manager.getConnection(message.connectionId);
      if (connection === null) {
        return [];
      }
      if (tenantId !== null && tenantId !== connection.tenantId) {
        logger.warn({ connection: connection.connectionId }, 'SSE 连接的租户与消息租户不匹配，忽略投递');
        return [];
      }
      return [connection];
    }
    if (message.userType !== null && message.userId !== null) {
      return this.manager.getConnectionsByUser(tenantId, message.userType, message.userId);
    }
    if (message.userType !== null) {
      return this.manager.getConnectionsByUserType(tenantId, message.userType);
    }
    return [];
  }

  /** 开始心跳：按固定间隔（上一轮结束后再计时）检查全部连接。 */
  start(): void {
    this.scheduleHeartbeat();
  }

  private scheduleHeartbeat(): void {
    if (this.stopped) {
      return;
    }
    this.heartbeatTimer = setTimeout(() => {
      void this.heartbeat().finally(() => this.scheduleHeartbeat());
    }, this.options.heartbeatIntervalMs);
    this.heartbeatTimer.unref();
  }

  /**
   * 一轮心跳（SseHeartbeatScheduler#heartbeat）：登录令牌的过期时间已过发 close TOKEN_INVALID，超过 3 个周期没有写出
   * 成功按僵尸连接移除，否则写心跳，写出失败移除。之后复核仍在的连接的凭据（Java 没有）：登出、禁用、令牌失效时
   * 同样发 close TOKEN_INVALID，后端故障只记警告。
   */
  async heartbeat(): Promise<void> {
    const now = Date.now();
    for (const connection of this.manager.all()) {
      try {
        if (now > connection.user.expiresTime.getTime()) {
          this.manager.close(connection, SseCloseReason.TOKEN_INVALID);
          continue;
        }
        if (now - connection.lastActiveTime > this.options.heartbeatIntervalMs * ZOMBIE_HEARTBEAT_TIMES) {
          logger.warn({ connection: connection.connectionId }, 'SSE 连接超过 3 个心跳周期未活跃，清理连接');
          this.manager.abort(connection);
          continue;
        }
        if (connection.send(encodeHeartbeat(now), now) === 'FAILED') {
          logger.info({ connection: connection.connectionId }, 'SSE 心跳发送失败，移除连接');
          this.manager.abort(connection);
        }
      } catch (error) {
        logger.error({ err: error, connection: connection.connectionId }, 'SSE 心跳异常');
      }
    }
    for (const connection of this.manager.all()) {
      const status = await recheckCredential(connection.user, connection.credential);
      if (status === 'invalid' && !connection.isClosed) {
        logger.info({ connection: connection.connectionId }, 'SSE 连接的凭据已失效，关闭连接');
        this.manager.close(connection, SseCloseReason.TOKEN_INVALID);
      } else if (status === 'unknown') {
        logger.warn({ connection: connection.connectionId }, 'SSE 连接的凭据复核失败，保留连接');
      }
    }
  }

  /** 停止服务（SseHeartbeatScheduler#stop）：停止心跳，拒绝新连接，向全部连接发 close SHUTDOWN 后结束。 */
  shutdown(): void {
    this.stopped = true;
    if (this.heartbeatTimer !== null) {
      clearTimeout(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    this.manager.shutdown();
  }
}

function writeEmpty(response: Response, status: number): void {
  response.statusCode = status;
  response.end();
}
