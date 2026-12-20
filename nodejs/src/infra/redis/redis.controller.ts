import { Controller, Inject } from '@nestjs/common';

import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';
import { requirePermission, Route } from '../../framework/web/route.js';
import { Ctx, type WebContext } from '../../framework/web/web-context.js';
import { type CommonResult, success } from '../../framework/common/pojo/common-result.js';
import { getMonitorInfo, type RedisMonitorRespVO } from './redis-monitor.js';

/** RedisController：管理后台 - Redis 监控（不忽略租户，只需权限）。 */
@Controller()
export class RedisController {
  constructor(@Inject(REDIS_CLIENT) private readonly redis: RedisClient) {}

  @Route('GET', '/infra/redis/get-monitor-info', requirePermission('infra:redis:get-monitor-info'))
  async getRedisMonitorInfo(@Ctx() ctx: WebContext): Promise<CommonResult<RedisMonitorRespVO>> {
    // 不访问数据库、不取租户作用域：权限码要显式判定
    await ctx.authorize();
    return success(await getMonitorInfo(this.redis));
  }
}
