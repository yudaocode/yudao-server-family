/**
 * 定时任务的装配：调度器（framework/job 的 JobScheduler，全局提供，system 在 onModuleInit 登记自己的处理器）、任务与执行
 * 日志的服务和接口、infra 自带的三个清理处理器。
 *
 * 生命周期（同 Go 的停机顺序）：onApplicationBootstrap 时全部处理器已登记，按 infra_job 加载开启的任务；停机时
 * beforeApplicationShutdown 先 standby（不再触发、不再开始新的尝试，对应 Spring 先停 Quartz、再关 Web 服务器），HTTP 排空后
 * onApplicationShutdown 最多等 10 秒让正在执行的处理器结束，到期中止处理器再至多等 3 秒。
 */
import {
  type BeforeApplicationShutdown,
  type DynamicModule,
  Global,
  Inject,
  Injectable,
  Module,
  type OnApplicationBootstrap,
  type OnApplicationShutdown,
  type OnModuleInit,
} from '@nestjs/common';
import { DataSource } from 'typeorm';

import { ZoneClock } from '../../framework/db/zone-clock.js';
import { JobScheduler } from '../../framework/job/scheduler.js';
import { getLogger } from '../../framework/config/logger.js';
import { infraCleanHandlers } from './job-clean.handlers.js';
import { JobController, JobLogController } from './job.controller.js';
import { JobLogRepository, JobRepository } from './job.repository.js';
import { JobService } from './job.service.js';
import { JobLogService } from './job-log.service.js';

import { REDIS_CLIENT, type RedisClient } from '../../framework/redis/redis.js';

const JOB_CLUSTER = Symbol('JOB_CLUSTER');
const logger = getLogger('job');

/** 停机时等待正在执行的处理器的时限。 */
const STOP_TIMEOUT_MS = 10_000;

@Injectable()
class JobLifecycle implements OnModuleInit, OnApplicationBootstrap, BeforeApplicationShutdown, OnApplicationShutdown {
  constructor(
    @Inject(JOB_CLUSTER) private readonly cluster: boolean,
    @Inject(REDIS_CLIENT) private readonly redis: RedisClient,
    @Inject(JobScheduler) private readonly scheduler: JobScheduler,
    @Inject(JobService) private readonly jobs: JobService,
    @Inject(JobLogService) private readonly logs: JobLogService,
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
  ) {}

  onModuleInit(): void {
    this.scheduler.register(...infraCleanHandlers(this.logs, this.dataSource, this.clock));
  }

  async onApplicationBootstrap(): Promise<void> {
    await this.jobs.start(this.cluster ? this.redis : undefined);
  }

  beforeApplicationShutdown(): void {
    this.scheduler.standby();
    logger.info({}, '定时任务调度已停止接受触发');
  }

  async onApplicationShutdown(): Promise<void> {
    const finished = await this.scheduler.stop(STOP_TIMEOUT_MS);
    logger.info({ finished }, '定时任务的处理器已全部结束');
  }
}

@Global()
@Module({
  controllers: [JobController, JobLogController],
  providers: [
    JobRepository,
    JobLogRepository,
    JobLogService,
    {
      provide: JobScheduler,
      useFactory: (logs: JobLogService, clock: ZoneClock) => new JobScheduler(logs, clock.timeZone),
      inject: [JobLogService, ZoneClock],
    },
    JobService,
    JobLifecycle,
  ],
  exports: [JobScheduler],
})
export class JobModule {
  static forRoot(enabled: boolean): DynamicModule {
    return { module: JobModule, providers: [{ provide: JOB_CLUSTER, useValue: enabled }] };
  }
}
