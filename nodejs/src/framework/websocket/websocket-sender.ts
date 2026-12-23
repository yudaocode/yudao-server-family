/**
 * WebSocket 消息发送（AbstractWebSocketMessageSender + LocalWebSocketMessageSender）：本地或跨实例投递。
 */
import { subscribe, type Bus, type SenderConfig } from '../mq/push.js';
import type { RedisClient } from '../redis/redis.js';
import { fastSimpleUuid } from '../common/util/id/uuid.js';
import { getLogger } from '../config/logger.js';
import { toJacksonJson } from '../web/json/json-response.js';
import type { WebSocketSession, WebSocketSessionManager } from './websocket-session.js';

const logger = getLogger('websocket');

/** 发送目标（WebSocketPushMessage 的 sessionId、userType、userId、tenantId）。 */
export interface WebSocketTarget {
  /** 消息的租户：不为 null 时只投递该租户的会话（指定会话时同样校验，防止伪造会话编号跨租户）；null 为系统级广播。 */
  readonly tenantId: bigint | null;
  readonly sessionId?: string | null;
  readonly userType?: number | null;
  /** 为 null 时发给该用户类型的全部会话。 */
  readonly userId?: bigint | null;
}

export class WebSocketMessageSender {
  constructor(private readonly manager: WebSocketSessionManager) {}

  private bus?: Bus;

  async subscribe(config: SenderConfig, redis: RedisClient): Promise<void> {
    this.bus = await subscribe('websocket', config, redis, (m) => {
      this.deliver(m, m.messageType, m.messageContent, m.eventId);
    });
  }

  /** 在途请求仍可能推送，等 HTTP 排空之后再关闭（onModuleDestroy、beforeApplicationShutdown 都早于排空）。 */
  async onApplicationShutdown(): Promise<void> {
    await this.bus?.close();
  }

  /** 发送消息内容（JSON 文本），返回事件编号。 */
  async send(target: WebSocketTarget, messageType: string, messageContent: string | null): Promise<string> {
    const eventId = fastSimpleUuid();
    if (this.bus) {
      await this.bus.publish({
        sessionId: target.sessionId ?? null,
        userType: target.userType ?? null,
        userId: target.userId ?? null,
        messageType, messageContent, eventId,
        tenantId: target.tenantId,
        timestamp: Date.now(),
      });
    } else {
      this.deliver(target, messageType, messageContent, eventId);
    }
    return eventId;
  }

  private deliver(target: WebSocketTarget, messageType: string | null, messageContent: string | null, eventId: string | null): void {
    const sessions = this.sessionsOf(target);
    if (sessions.length === 0) {
      logger.debug({ eventId, messageType }, 'WebSocket 消息未匹配到会话');
      return;
    }
    // JsonWebSocketMessage {type, content} 经 Jackson 序列化
    const payload = toJacksonJson({ type: messageType, content: messageContent });
    for (const session of sessions) {
      if (!session.isOpen) {
        logger.error({ session: session.id, eventId, messageType }, 'WebSocket 会话已关闭，未发送');
        continue;
      }
      if (session.sendText(payload)) {
        // Java 按 INFO 记下整条消息；这里不记内容
        logger.debug({ session: session.id, eventId, messageType }, 'WebSocket 发送消息成功');
      }
    }
  }

  /** sendObject：内容按 Jackson 序列化成 JSON 文本。 */
  sendObject(target: WebSocketTarget, messageType: string, content: unknown): Promise<string> {
    return this.send(target, messageType, toJacksonJson(content));
  }

  /** AbstractWebSocketMessageSender#getSessionList：指定会话 → 指定用户 → 指定用户类型，再按租户过滤。 */
  private sessionsOf(target: WebSocketTarget): WebSocketSession[] {
    const { tenantId } = target;
    let sessions: WebSocketSession[] = [];
    if (target.sessionId !== undefined && target.sessionId !== null && target.sessionId !== '') {
      const session = this.manager.getSession(target.sessionId);
      sessions = session === null ? [] : [session];
    } else if (target.userType !== undefined && target.userType !== null && target.userId !== undefined && target.userId !== null) {
      sessions = this.manager.getSessionsByUser(target.userType, target.userId);
    } else if (target.userType !== undefined && target.userType !== null) {
      sessions = this.manager.getSessionsByUserType(target.userType, tenantId);
    }
    return tenantId === null ? sessions : sessions.filter((session) => session.user.tenantId === tenantId);
  }
}
