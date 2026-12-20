/**
 * system 模块的定时任务处理器（Java module/system/job：TokenCleanJob、DemoJob），在 onModuleInit 登记到调度器。
 */
import { Inject, Injectable, type OnModuleInit } from '@nestjs/common';
import { DataSource } from 'typeorm';

import { cleanBefore } from '../../framework/db/clean.js';
import { notDeleted, toBigInt } from '../../framework/db/columns.js';
import { selectCount } from '../../framework/db/where.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { type JobHandler, JobScheduler } from '../../framework/job/scheduler.js';
import { ChmTable, javaLongHashCode } from '../../framework/common/util/properties/properties.js';
import { getLogger } from '../../framework/config/logger.js';
import { applyTenant, TenantScope } from '../../framework/tenant/tenant-scope.js';
import { toJacksonJson } from '../../framework/web/json/json-response.js';
import { Tables } from '../entity/tables.js';

const logger = getLogger('job');

/** 令牌清理的保留天数与每批删除条数（TokenCleanJob 的常量）。 */
const TOKEN_CLEAN_RETAIN_DAY = 14;
const TOKEN_CLEAN_LIMIT = 100;

@Injectable()
export class SystemJobHandlers implements OnModuleInit {
  constructor(
    @Inject(JobScheduler) private readonly scheduler: JobScheduler,
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  onModuleInit(): void {
    this.scheduler.register(this.tokenCleanJob(), this.demoJob());
  }

  /** TokenCleanJob：物理删除过期 14 天的刷新令牌与访问令牌（忽略租户，按 expires_time）。 */
  private tokenCleanJob(): JobHandler {
    const clean = (table: string): Promise<number> =>
      cleanBefore(this.dataSource.manager, this.clock, table, 'expires_time', TOKEN_CLEAN_RETAIN_DAY, TOKEN_CLEAN_LIMIT);
    return {
      name: 'tokenCleanJob',
      async execute(): Promise<string> {
        const refreshCount = await clean(Tables.OAUTH2_REFRESH_TOKEN);
        logger.info({}, `[execute][定时执行清理刷新令牌数量 (${refreshCount}) 个]`);
        const accessCount = await clean(Tables.OAUTH2_ACCESS_TOKEN);
        logger.info({}, `[execute][定时执行清理访问令牌数量 (${accessCount}) 个]`);
        return `定时执行清理刷新令牌数量 ${refreshCount} 个，访问令牌数量 ${accessCount} 个`;
      },
    };
  }

  /**
   * DemoJob（@TenantJob）：逐个租户统计用户数量，结果是「租户编号 → 用户数量：N」的 JSON 对象。租户取全部未删除的
   * （TenantServiceImpl#getTenantIdList，含停用与过期的），用户按租户、不套数据权限（调度没有登录用户）。某个租户出错时
   * 该租户的值是错误文案；没有租户时返回 null（日志的结果不写）。与 Java 的差异（同 Go）：各租户按编号升序依次执行
   * （Java parallelStream 并行）；键的顺序按 ConcurrentHashMap 依次放入后的遍历顺序（Java 的桶内顺序取决于并行写入的
   * 先后，只有放入顺序相同时才一致）。
   */
  private demoJob(): JobHandler {
    const manager = (): DataSource['manager'] => this.dataSource.manager;
    return {
      name: 'demoJob',
      async execute(): Promise<string | null> {
        const tenants = await notDeleted(manager().createQueryBuilder().from(Tables.TENANT, 't'), 't')
          .select('t.id', 'id')
          .orderBy('t.id')
          .getRawMany<{ id: unknown }>();
        if (tenants.length === 0) {
          return null;
        }
        const results = new Map<string, string>();
        for (const tenant of tenants) {
          const tenantId = toBigInt(tenant.id);
          try {
            const query = applyTenant(
              notDeleted(manager().createQueryBuilder().from(Tables.USERS, 'u'), 'u'),
              TenantScope.of(tenantId),
              'u',
            );
            results.set(String(tenantId), `用户数量：${await selectCount(query)}`);
          } catch (error) {
            logger.error({ tenantId: String(tenantId), err: error }, '[execute][租户执行 Job 发生异常');
            results.set(String(tenantId), error instanceof Error ? error.message : String(error));
          }
        }
        const table = new ChmTable(null, javaLongHashCode);
        for (const [key, value] of results) {
          table.put(key, value);
        }
        const members = table.entries().map(({ key, value }) => `"${key}":${toJacksonJson(value)}`);
        return `{${members.join(',')}}`;
      },
    };
  }
}
