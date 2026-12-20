/**
 * SSE 事件帧（SseEventEncoder），文本按 Spring 6.2.19 SseEmitter.SseEventBuilderImpl：每个字段一行 `名字:值`，
 * 按调用顺序输出，事件以空行结束；data 按 Jackson 序列化的 JSON 文本。
 */
import { isBlank } from '../common/util/string/string.js';
import { toJacksonJson } from '../web/json/json-response.js';

/** SSE 的消息（SseMessage）。 */
export interface SseMessage {
  readonly connectionId: string | null;
  readonly userType: number | null;
  readonly userId: bigint | null;
  readonly messageType: string;
  readonly messageContent: string | null;
  readonly eventId: string;
  /** 为 null 表示系统级消息，不按租户过滤。 */
  readonly tenantId: bigint | null;
  readonly timestamp: number;
}

/** SseCloseReasonEnum：名字、是否重连、描述（close 事件的 message，Vue3 页面直接展示）。 */
export const SseCloseReason = {
  REPLACED: { name: 'REPLACED', reconnect: false, description: '同一客户端重新连接，旧连接被替换' },
  CLIENT_CLOSE: { name: 'CLIENT_CLOSE', reconnect: false, description: '客户端主动关闭' },
  SHUTDOWN: { name: 'SHUTDOWN', reconnect: true, description: '服务端停机，请重连其它节点' },
  TOKEN_INVALID: { name: 'TOKEN_INVALID', reconnect: false, description: '访问令牌已失效，请重新登录' },
} as const;

export type SseCloseReason = (typeof SseCloseReason)[keyof typeof SseCloseReason];

export const EVENT_CONNECTED = 'connected';
export const EVENT_CLOSE = 'close';
/** 未指定消息类型时的事件名，与浏览器 EventSource 的默认事件一致。 */
export const EVENT_DEFAULT = 'message';

/** 业务事件：`event:{类型}`、`id:{事件编号}`、`data:{type, content, eventId, timestamp}`。 */
export function encodeMessage(message: SseMessage): string {
  const data = toJacksonJson({
    type: message.messageType,
    content: message.messageContent,
    eventId: message.eventId,
    timestamp: message.timestamp,
  });
  // StrUtil.blankToDefault
  const name = sanitizeField(message.messageType);
  let frame = `event:${isBlank(name) ? EVENT_DEFAULT : name}\n`;
  const eventId = sanitizeField(message.eventId);
  if (eventId !== '') {
    frame += `id:${eventId}\n`;
  }
  return `${frame}${dataLines(data)}\n`;
}

/** 连接成功事件：`retry:{重连毫秒}`、`event:connected`、`data:{connectionId, heartbeatInterval, retryInterval, serverTime}`。 */
export function encodeConnected(connectionId: string, heartbeatIntervalMs: number, retryIntervalMs: number, now: number): string {
  const data = toJacksonJson({
    connectionId,
    heartbeatInterval: heartbeatIntervalMs,
    retryInterval: retryIntervalMs,
    serverTime: now,
  });
  return `retry:${retryIntervalMs}\nevent:${EVENT_CONNECTED}\n${dataLines(data)}\n`;
}

/** 关闭事件：`event:close`、`data:{reason, reconnect, message}`。 */
export function encodeClose(reason: SseCloseReason): string {
  const data = toJacksonJson({ reason: reason.name, reconnect: reason.reconnect, message: reason.description });
  return `event:${EVENT_CLOSE}\n${dataLines(data)}\n`;
}

/** 心跳注释帧 `:ping {毫秒}`，不会触发前端的 onmessage。 */
export function encodeHeartbeat(now: number): string {
  return `:ping ${now}\n\n`;
}

/** appendData：含换行时按行拆成多个 data 字段（String#split 保留末尾的空段），客户端用 \n 重新拼接。 */
function dataLines(data: string): string {
  return data
    .split(/\r\n|\r|\n/)
    .map((line) => `data:${line}\n`)
    .join('');
}

/** 去掉 id、event 字段里的换行，避免注入额外的字段。 */
function sanitizeField(value: string): string {
  return value.replace(/[\r\n]/g, '');
}
