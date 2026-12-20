/** 社交平台客户端（SOCIAL_PLATFORM）的工厂：授权 state 存 Redis，测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE 改发请求。 */
import type { FactoryProvider } from '@nestjs/common';

import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import { SocialClient } from './provider/client.js';
import { RedisStateStore } from './provider/state.js';
import { SOCIAL_API_BASE_OVERRIDE, SOCIAL_PLATFORM } from './social.service.js';

export const socialPlatformProvider: FactoryProvider<SocialClient> = {
  provide: SOCIAL_PLATFORM,
  useFactory: (redis: RedisClient, baseOverride: string) => new SocialClient({ state: new RedisStateStore(redis), baseOverride }),
  inject: [REDIS_CLIENT, SOCIAL_API_BASE_OVERRIDE],
};
