/** 等待消息服务器确认、关闭连接的时限。 */
export const BROKER_TIMEOUT_MS = 5_000;

/** 限时等待 work：到期以 message 失败。只是不再等待，操作可能仍会完成；迟到的结果与错误都丢弃。 */
export async function within<T>(work: Promise<T>, message: string, timeoutMs = BROKER_TIMEOUT_MS): Promise<T> {
  let timer: NodeJS.Timeout | undefined;
  const expired = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(message)), timeoutMs);
  });
  try {
    return await Promise.race([work, expired]);
  } finally {
    clearTimeout(timer);
  }
}
