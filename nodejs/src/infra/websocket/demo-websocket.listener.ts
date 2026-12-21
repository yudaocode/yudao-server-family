/**
 * WebSocket 示例：单发与群发消息（DemoWebSocketMessageListener）。
 */
import type { WebSocketListener } from '../../framework/websocket/websocket-hub.js';
import type { WebSocketMessageSender } from '../../framework/websocket/websocket-sender.js';
import type { WebSocketSession } from '../../framework/websocket/websocket-session.js';
import { UserType } from '../../framework/common/enums/user-type.js';
import { coerceField, decodeJsonBytes, requireObject } from '../../framework/web/json/json-decode.js';

export class DemoWebSocketListener implements WebSocketListener {
  readonly type = 'demo-message-send';

  constructor(private readonly sender: WebSocketMessageSender) {}

  /**
   * content 按 DemoSendMessage {toUserId, text}（Jackson 规则，toUserId 的空串为 null）解析；为 null 或空串时 Java 解析得到
   * null 后空指针，这里同样抛错由处理器记日志。toUserId 有值时单发给该管理员，否则群发给全部管理员，都限定在发送者的租户
   * （TenantUtils.execute(会话的租户)）。
   */
  async onMessage(session: WebSocketSession, content: string | null): Promise<void> {
    if (content === null || content === '') {
      throw new Error('DemoSendMessage 为 null');
    }
    const message = requireObject(decodeJsonBytes(Buffer.from(content, 'utf8')));
    const toUserId = coerceField('long', message.toUserId ?? null, 'toUserId') as bigint | null;
    const text = coerceField('string', message.text ?? null, 'text') as string | null;
    const tenantId = session.user.tenantId;
    if (toUserId !== null) {
      await this.sender.sendObject({ tenantId, userType: UserType.ADMIN, userId: toUserId }, 'demo-message-receive', {
        fromUserId: session.user.id,
        text,
        single: true,
      });
      return;
    }
    await this.sender.sendObject({ tenantId, userType: UserType.ADMIN }, 'demo-message-receive', {
      fromUserId: session.user.id,
      text,
      single: false,
    });
  }
}
