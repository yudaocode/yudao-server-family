/**
 * 验证码存储的 Redis 实现（AJ CaptchaCacheService 的 Redis 版）。
 */
import type { CaptchaStore } from '../captcha/captcha-store.js';
import type { RedisClient } from './redis.js';

export class RedisCaptchaStore implements CaptchaStore {
  constructor(private readonly redis: RedisClient) {}

  async set(key: string, value: string, ttlSeconds: number): Promise<void> {
    await this.redis.set(key, value, { expiration: { type: 'EX', value: ttlSeconds } });
  }

  async take(key: string): Promise<string | null> {
    return this.redis.getDel(key);
  }

  async delete(key: string): Promise<boolean> {
    return (await this.redis.del(key)) > 0;
  }
}
