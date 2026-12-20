/** SseCloseReasonEnum：名字、是否重连、描述（close 事件的 message，Vue3 页面直接展示）。 */
export const SseCloseReason = {
  REPLACED: { name: 'REPLACED', reconnect: false, description: '同一客户端重新连接，旧连接被替换' },
  CLIENT_CLOSE: { name: 'CLIENT_CLOSE', reconnect: false, description: '客户端主动关闭' },
  SHUTDOWN: { name: 'SHUTDOWN', reconnect: true, description: '服务端停机，请重连其它节点' },
  TOKEN_INVALID: { name: 'TOKEN_INVALID', reconnect: false, description: '访问令牌已失效，请重新登录' },
} as const;

export type SseCloseReason = (typeof SseCloseReason)[keyof typeof SseCloseReason];
