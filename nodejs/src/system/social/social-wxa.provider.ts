/** 订阅消息客户端（WXA_CLIENT）与配置（WXA_OPTIONS）的工厂：令牌存 Redis，测试开关 YUDAO_SOCIAL_API_BASE_OVERRIDE 改发请求。 */
import type { FactoryProvider } from '@nestjs/common';

import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import { adaptRedis, WxaClient } from './social-wxa.client.js';
import { WXA_CLIENT, WXA_OPTIONS, WXA_REDIS_KEY_PREFIX, type WxaOptions, wxaOptionsFromEnv } from './social-wxa.service.js';
import { SOCIAL_API_BASE_OVERRIDE } from './social.service.js';

export const wxaOptionsProvider: FactoryProvider<WxaOptions> = {
  provide: WXA_OPTIONS,
  useFactory: () => wxaOptionsFromEnv(process.env),
};

export const wxaClientProvider: FactoryProvider<WxaClient> = {
  provide: WXA_CLIENT,
  useFactory: (redis: RedisClient, baseOverride: string) =>
    new WxaClient({ redis: adaptRedis(redis), keyPrefix: WXA_REDIS_KEY_PREFIX, baseOverride }),
  inject: [REDIS_CLIENT, SOCIAL_API_BASE_OVERRIDE],
};
