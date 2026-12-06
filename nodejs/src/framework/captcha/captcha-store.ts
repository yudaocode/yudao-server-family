/** 验证码的键值存储（AJ CaptchaCacheService）。Redis 实现在 framework/redis，单测用内存实现。 */
export interface CaptchaStore {
  /** 写入并设置过期秒数。 */
  set(key: string, value: string, ttlSeconds: number): Promise<void>;
  /** 原子地读取并删除（GETDEL），同一个键并发调用时只有一个拿到值；不存在时为 null。 */
  take(key: string): Promise<string | null>;
  /** 删除，返回删除前是否存在。 */
  delete(key: string): Promise<boolean>;
}

/** 进程内实现，只给单测用。 */
export class MemoryCaptchaStore implements CaptchaStore {
  readonly values = new Map<string, { value: string; expiresAt: number }>();

  set(key: string, value: string, ttlSeconds: number): Promise<void> {
    this.values.set(key, { value, expiresAt: Date.now() + ttlSeconds * 1000 });
    return Promise.resolve();
  }

  take(key: string): Promise<string | null> {
    const entry = this.values.get(key);
    this.values.delete(key);
    return Promise.resolve(entry && entry.expiresAt > Date.now() ? entry.value : null);
  }

  delete(key: string): Promise<boolean> {
    const entry = this.values.get(key);
    this.values.delete(key);
    return Promise.resolve(entry !== undefined && entry.expiresAt > Date.now());
  }
}
