/**
 * 定时任务（JobServiceImpl），调度在 framework/job（nodejs/AGENTS.md 第 9 节）。做法同 Go infra/job/service.go。
 *
 * 调度以 infra_job 为准。任务的改动与本实例的调度对齐在同一把进程内的锁里串行：创建、修改（处理器名查重 → 写库 → 替换
 * 调度）、改状态、删除、「执行一次」（确认存在 → 排队）、启动与「同步」（读库 → 对齐调度）。本地模式只有一个实例，同一处理器
 * 名的并发创建因此只有一个成功，修改的查重用同一约束；删除之后不会再有新的排队，已排队未开始的随删除取消。
 *
 * 进程内的锁不约束其它实例。集群模式下创建、修改另在写库事务里持有数据库行锁，锁后重新读任务和查重（lockJobWrites，对应
 * Quartz 以处理器名为 JobKey 拒绝同名任务），其它实例的改动靠每秒轮询和认领后的复核对齐。
 *
 * 客户端断开不会取消处理函数（nodejs/AGENTS.md 第 7 节），写库成功后按写入的值（锁内与库一致）替换调度、不再读库。写库
 * 返回 MySQL 自己的错误（如主键冲突）时语句没有写入，保持当前调度；其它错误（连接中断、超时，提交与否不确定）另读一次
 * 本次请求涉及的任务、按库对齐调度：修改、删除按编号，创建只认与本次写入的各列一致的行。重读也失败时只记日志，由「同步」
 * 对齐。
 */
import { Inject, Injectable } from '@nestjs/common';
import { DataSource, type EntityManager } from 'typeorm';

import { insertAudit, type InsertKey, isPostgres, setIfNotNull, sqlValue, updateAudit } from '../../framework/db/columns.js';
import { param } from '../../framework/db/where.js';
import type { PageResult } from '../../framework/common/pojo/page-result.js';
import { ZoneClock } from '../../framework/db/zone-clock.js';
import { readCommittedTransaction } from '../../framework/db/database.js';
import { exception, ServiceException, SystemError } from '../../framework/common/exception/service-exception.js';
import { type Cron, InvalidCronError, parseCron, validCron } from '../../framework/job/cron.js';
import { nextAfter, nextTimes } from '../../framework/job/cron-next.js';
import type { RedisClient } from '../../framework/redis/redis.js';
import { type JobDefinition, JobScheduler } from '../../framework/job/scheduler.js';
import { getLogger } from '../../framework/config/logger.js';
import { JobStatus } from '../enums/index.js';
import { ErrorCodes } from '../enums/error-code.js';
import type { JobSaveReqVO } from './job.dto.js';
import { byIds, type Job, type JobFilter, type JobPageQuery, JobRepository } from './job.repository.js';

const logger = getLogger('job');

/** get_next_times 的 count 上限。Java 按 count 预分配列表并逐个计算，没有上限；这里超过时按系统异常。 */
const MAX_NEXT_TIMES = 10_000;

/** 写库前算出的第一次触发，写库成功后按它调度（applyPlanned）。 */
interface FirePlan {
  expression: string;
  first: number;
}

/** Quartz scheduleJob/rescheduleJob 的「will never fire」（SchedulerException，按系统异常）。 */
class TriggerWillNeverFireError extends SystemError {
  constructor(expression: string) {
    super(`Based on configured schedule, the given trigger will never fire: ${JSON.stringify(expression)}`);
  }
}

@Injectable()
export class JobService {
  /** 任务改动与调度对齐的锁（见文件注释）。 */
  private tail: Promise<void> = Promise.resolve();
  /** 集群模式（start 传入 redis）。 */
  private clustered = false;

  constructor(
    @Inject(DataSource) private readonly dataSource: DataSource,
    @Inject(JobRepository) private readonly repository: JobRepository,
    @Inject(ZoneClock) private readonly clock: ZoneClock,
    @Inject(JobScheduler) private readonly scheduler: JobScheduler,
  ) {}

  private get manager(): EntityManager {
    return this.dataSource.manager;
  }

  /** 在锁内依次执行 action。 */
  private locked<T>(action: () => Promise<T>): Promise<T> {
    const run = this.tail.then(action);
    this.tail = run.then(
      () => undefined,
      () => undefined,
    );
    return run;
  }

  /**
   * 启动时加载开启的任务。处理器未登记的开启任务跳过并记警告：Java 启动只恢复 Quartz 存储（qrtz_*）里已有的任务，
   * 全新的库什么都不跑，而根 SQL 的 infra_job 有四个开启的其它模块任务（如每 5 秒的 ai2IndexJob）。
   */
  async start(redis?: RedisClient): Promise<void> {
    if (redis) {
      this.clustered = true;
      this.scheduler.enableCluster(redis, async (definition, manual) => {
        const row = await this.getJob(definition.id);
        if (row === null) {
          return null;
        }
        // 手动触发按触发时的定义执行（Java 触发时把参数放进 JobDataMap），暂停的任务也执行
        if (manual) {
          return definition;
        }
        return row.status === JobStatus.NORMAL ? definitionOf(row) : null;
      }, () => this.reconcileAll(false, true));
    }
    const count = await this.reconcileAll(false);
    logger.info({ count }, '定时任务调度已启动');
  }

  /** JobServiceImpl#syncJob：按库重建调度。开启的任务（含处理器未登记的，到点写失败日志）重新调度，暂停与已删除的停止调度。 */
  async syncJob(): Promise<void> {
    const count = await this.reconcileAll(true);
    logger.info({ count }, '[syncJob][同步完成]');
  }

  /** 按 infra_job 全量对齐调度。读库失败时不改动当前调度、抛出错误。 */
  private reconcileAll(scheduleUnknown: boolean, polling = false): Promise<number> {
    return this.locked(async () => {
      const rows = await this.repository.selectList(this.manager, this.clock);
      const present = new Set(rows.map((row) => row.id));
      // 含只有排队中手动触发的任务：库里已删除（含直接写库）时取消这些排队
      for (const id of this.scheduler.knownIds()) {
        if (!present.has(id)) {
          logger.info({ jobId: String(id) }, '定时任务已不在库中，停止调度');
          this.scheduler.remove(id);
        }
      }
      let count = 0;
      for (const row of rows) {
        if (polling && row.status === JobStatus.NORMAL &&
            (this.scheduler.matches(definitionOf(row)) || !this.scheduler.hasHandler(row.handlerName))) continue;
        if (scheduleUnknown) {
          this.scheduler.unschedule(row.id); // Java 先 deleteJob 再 addJob，不保留原来的计划时刻
        }
        if (this.apply(row, scheduleUnknown)) {
          count++;
        }
      }
      return count;
    });
  }

  /**
   * 按任务的当前状态替换调度：开启的调度，暂停的停止调度（保留计划时刻与排队中的手动触发）。takeover 见 JobScheduler#schedule。
   * 调用方持有锁。
   */
  private apply(row: Job, scheduleUnknown: boolean, takeover = false): boolean {
    if (row.status !== JobStatus.NORMAL) {
      this.scheduler.pause(definitionOf(row));
      return false;
    }
    if (!this.scheduler.hasHandler(row.handlerName)) {
      if (!scheduleUnknown) {
        logger.warn({ jobId: String(row.id), handler: row.handlerName }, '定时任务的处理器未登记，启动时跳过；「同步」后按 Java 调度');
        this.scheduler.unschedule(row.id);
        return false;
      }
      logger.warn({ jobId: String(row.id), handler: row.handlerName }, '定时任务的处理器未登记，到点将写失败日志');
    }
    return this.scheduler.schedule(definitionOf(row), takeover);
  }

  /** 创建、修改写库之后按写库前算好的第一次触发调度：已过时立即触发一次。其余情形同 apply。调用方持有锁。 */
  private applyPlanned(row: Job, plan: FirePlan): boolean {
    if (
      row.status !== JobStatus.NORMAL ||
      row.cronExpression !== plan.expression ||
      !this.scheduler.hasHandler(row.handlerName)
    ) {
      return this.apply(row, true);
    }
    return this.scheduler.scheduleFirst(definitionOf(row), plan.first);
  }

  /**
   * 写库出错后对齐调度。MySQL、PostgreSQL 明确返回语句失败时没有写入，保持当前调度；其它错误（写入可能已提交）按库重读 filter 选中的任务：
   * 未删除的按状态替换调度，ids 中已不在库中的停止调度并取消排队中的手动触发。重读失败时保留当前调度、记日志。
   * plan 不为 null 时（创建、修改）重读到的行按写库前算好的第一次触发调度。调用方持有锁。
   */
  private async refresh(writeError: unknown, filter: JobFilter, ids: readonly bigint[], plan: FirePlan | null): Promise<void> {
    if (notWritten(writeError)) {
      return;
    }
    let rows: Job[];
    try {
      rows = await this.repository.selectList(this.manager, this.clock, filter);
    } catch (error) {
      logger.error(
        { jobIds: ids.map(String), err: error },
        '写库出错后重读定时任务失败，调度可能与库不一致，请执行「同步」',
      );
      return;
    }
    const present = new Set<bigint>();
    for (const row of rows) {
      present.add(row.id);
      if (plan !== null) {
        this.applyPlanned(row, plan);
      } else {
        this.apply(row, true, true);
      }
    }
    for (const id of ids) {
      if (!present.has(id)) {
        this.scheduler.remove(id);
      }
    }
  }

  /**
   * JobServiceImpl#createJob：校验 CRON、处理器名唯一、处理器已登记；Java 加入 Quartz 时表达式不再触发
   * （如过去的年份）或计算出错会抛异常并回滚，这里先算下一次触发，失败时按系统异常、不写库；写库在事务里，写完（等过锁）
   * 再按此刻重算一次，唯一的触发时刻已过时同样按系统异常并回滚（Quartz 在 INSERT 之后才建触发器）。请求里的 id 照写；Java 先以
   * INIT 插入、加入调度后改为 NORMAL，结果与直接写 NORMAL 相同。负数编号：Java 插入后回填生成键越界，createJob 有事务、
   * 随之回滚，不留行；这里在写库前返回同样的系统异常（同 Go）。PostgreSQL 上 @KeySequence 取序列值覆盖请求里的 id。
   */
  async createJob(operator: bigint | null, req: JobSaveReqVO): Promise<bigint> {
    const cronExpression = req.cronExpression ?? '';
    const handlerName = req.handlerName ?? '';
    validateCronExpression(cronExpression);
    return this.locked(async () => {
      await this.validateHandlerUnused(this.manager, handlerName, null);
      this.validateJobHandlerExists(handlerName);
      // Java 先插入（负数编号在这里失败）、再加入 Quartz（不再触发在这里失败）。PostgreSQL 上主键取序列值、不回填
      // 自增键，负数编号不生效、照常创建
      if (!isPostgres(this.manager)) {
        checkGeneratedKey(req.id);
      }
      const plan = this.validateWillFire(cronExpression);
      const now = new Date();
      const values: Record<string, unknown> = {
        name: req.name,
        status: JobStatus.NORMAL,
        handler_name: handlerName,
        cron_expression: cronExpression,
        retry_count: req.retryCount,
        retry_interval: req.retryInterval,
        monitor_timeout: req.monitorTimeout ?? 0,
        ...insertAudit(this.clock.format(now), operator),
      };
      const explicitId = req.id !== null && req.id !== 0n ? req.id : null;
      if (explicitId !== null) {
        values.id = explicitId;
      }
      setIfNotNull(values, 'handler_param', req.handlerParam);
      let id: bigint;
      let scheduled = plan;
      // 发出 INSERT 前确定的实际主键：PostgreSQL 上是序列值（请求里的 id 不生效），写库结果不确定时按它重读
      const key: InsertKey = { id: null };
      try {
        id = await this.writeTransaction(async (tx) => {
          if (this.clustered) {
            await this.validateHandlerUnused(tx, handlerName, null);
          }
          const inserted = await this.repository.insert(tx, values, key);
          // Java 在事务里 INSERT 之后才 scheduleJob：等锁期间唯一的触发时刻已过时这里失败，事务回滚
          scheduled = this.firstFireAfterWrite(cronExpression);
          return inserted;
        });
      } catch (error) {
        if (!rolledBack(error)) {
          await this.refresh(error, insertedRow(values, key.id, this.clock, now), [], plan);
        }
        throw error;
      }
      this.applyPlanned(
        {
          id,
          name: req.name ?? '',
          status: JobStatus.NORMAL,
          handlerName,
          handlerParam: req.handlerParam,
          cronExpression,
          retryCount: req.retryCount ?? 0,
          retryInterval: req.retryInterval ?? 0,
          monitorTimeout: req.monitorTimeout ?? 0,
          createTime: now,
        },
        scheduled,
      );
      return id;
    });
  }

  /**
   * JobServiceImpl#updateJob：只有开启状态可以修改；handlerParam 为 null 时不改（updateById 跳过 null），monitorTimeout
   * 为 null 时写 0。处理器名改成其它未删除任务在用的名字时报 1_001_001_001（Java 不校验，Quartz 仍按旧名执行；这里按任务
   * 编号调度、执行新处理器，同 Go）。
   */
  async updateJob(operator: bigint | null, req: JobSaveReqVO): Promise<void> {
    const cronExpression = req.cronExpression ?? '';
    const handlerName = req.handlerName ?? '';
    validateCronExpression(cronExpression);
    await this.locked(async () => {
      let job = await this.validateJobUpdatable(this.manager, req.id, handlerName);
      const plan = this.validateWillFire(cronExpression);
      const values: Record<string, unknown> = {
        name: req.name,
        handler_name: handlerName,
        cron_expression: cronExpression,
        retry_count: req.retryCount,
        retry_interval: req.retryInterval,
        monitor_timeout: req.monitorTimeout ?? 0,
        ...updateAudit(this.clock.format(new Date()), operator),
      };
      setIfNotNull(values, 'handler_param', req.handlerParam);
      let scheduled = plan;
      try {
        await this.writeTransaction(async (tx) => {
          if (this.clustered) {
            // 等锁期间其它实例可能改过处理器名、暂停或删除了任务
            job = await this.validateJobUpdatable(tx, req.id, handlerName);
          }
          await this.repository.updateById(tx, job.id, values);
          // Java 在事务里 updateById 之后才 rescheduleJob，同 createJob
          scheduled = this.firstFireAfterWrite(cronExpression);
        });
      } catch (error) {
        if (!rolledBack(error)) {
          await this.refresh(error, byIds([job.id]), [job.id], plan);
        }
        throw error;
      }
      this.applyPlanned(
        {
          ...job,
          name: req.name ?? '',
          handlerName,
          cronExpression,
          retryCount: req.retryCount ?? 0,
          retryInterval: req.retryInterval ?? 0,
          monitorTimeout: req.monitorTimeout ?? 0,
          handlerParam: req.handlerParam ?? job.handlerParam,
        },
        scheduled,
      );
    });
  }

  /** JobServiceImpl#updateJobStatus：只能改为开启或暂停，且与当前状态不同。 */
  async updateJobStatus(operator: bigint | null, id: bigint, status: number): Promise<void> {
    if (status !== JobStatus.NORMAL && status !== JobStatus.STOP) {
      throw exception(ErrorCodes.JOB_CHANGE_STATUS_INVALID);
    }
    await this.locked(async () => {
      const job = await this.validateJobExists(id);
      if (job.status === status) {
        throw exception(ErrorCodes.JOB_CHANGE_STATUS_EQUALS);
      }
      try {
        await this.repository.updateById(this.manager, id, {
          status,
          ...updateAudit(this.clock.format(new Date()), operator),
        });
      } catch (error) {
        await this.refresh(error, byIds([id]), [id], null);
        throw error;
      }
      this.apply({ ...job, status }, true, true);
    });
  }

  /** JobServiceImpl#triggerJob：校验存在后在后台执行一次，不等待结果、不重试，暂停的任务同样执行。 */
  async triggerJob(id: bigint): Promise<void> {
    await this.locked(async () => {
      const job = await this.validateJobExists(id);
      this.scheduler.trigger(definitionOf(job));
    });
  }

  /** JobServiceImpl#deleteJob：逻辑删除（写 updater）后停止调度，并取消排队中、尚未开始的手动执行。 */
  async deleteJob(operator: bigint | null, id: bigint): Promise<void> {
    await this.locked(async () => {
      await this.validateJobExists(id);
      await this.deleteJobsLocked(operator, [id]);
    });
  }

  /** JobServiceImpl#deleteJobList：先 selectByIds（空集合按系统异常），不校验存在，删除后同单个删除。 */
  async deleteJobList(operator: bigint | null, ids: readonly bigint[], empty: boolean): Promise<void> {
    if (empty) {
      throw new SystemError('JobMapper#selectByIds 的编号集合为空（IN ()）');
    }
    await this.locked(() => this.deleteJobsLocked(operator, ids));
  }

  private async deleteJobsLocked(operator: bigint | null, ids: readonly bigint[]): Promise<void> {
    try {
      await this.repository.deleteByIds(this.manager, ids, updateAudit(this.clock.format(new Date()), operator));
    } catch (error) {
      await this.refresh(error, byIds(ids), ids, null);
      throw error;
    }
    for (const id of ids) {
      this.scheduler.remove(id);
    }
  }

  /** JobServiceImpl#getJob。 */
  getJob(id: bigint): Promise<Job | null> {
    return this.repository.selectById(this.manager, this.clock, id);
  }

  /** JobServiceImpl#getJobPage。 */
  getJobPage(req: JobPageQuery): Promise<PageResult<Job>> {
    return this.repository.selectPage(this.manager, this.clock, req);
  }

  /**
   * JobController#getJobNextTimes：任务不存在返回空列表；表达式不能解析时按系统异常（CronUtils 抛
   * IllegalArgumentException），count 为负数同样（ArrayList 的容量不合法）。
   */
  async getJobNextTimes(id: bigint, count: number): Promise<Date[]> {
    const job = await this.getJob(id);
    if (job === null) {
      return [];
    }
    let cron: Cron;
    try {
      cron = parseCron(job.cronExpression);
    } catch (error) {
      throw new SystemError(`CRON 表达式 ${JSON.stringify(job.cronExpression)} 不正确`, { cause: error });
    }
    if (count < 0) {
      throw new SystemError(`Illegal Capacity: ${count}`);
    }
    if (count > MAX_NEXT_TIMES) {
      throw new SystemError(`count ${count} 超过上限 ${MAX_NEXT_TIMES}`);
    }
    return nextTimes(cron, Date.now(), count, this.scheduler.zoneOffsets()).map((millis) => new Date(millis));
  }

  private async validateJobExists(id: bigint | null, manager = this.manager): Promise<Job> {
    const job = id === null ? null : await this.repository.selectById(manager, this.clock, id); // selectById(null) 返回 null
    if (job === null) {
      throw exception(ErrorCodes.JOB_NOT_EXISTS);
    }
    return job;
  }

  /** updateJob 的校验：任务存在且开启、处理器已登记，改名时新名字没有被其它任务占用。 */
  private async validateJobUpdatable(manager: EntityManager, id: bigint | null, handlerName: string): Promise<Job> {
    const job = await this.validateJobExists(id, manager);
    if (job.status !== JobStatus.NORMAL) {
      throw exception(ErrorCodes.JOB_UPDATE_ONLY_NORMAL_STATUS);
    }
    this.validateJobHandlerExists(handlerName);
    if (handlerName !== job.handlerName) {
      await this.validateHandlerUnused(manager, handlerName, job.id);
    }
    return job;
  }

  /**
   * 处理器名没有被其它未删除的任务占用；exceptId 为修改中的任务。创建时（exceptId 为 null）对应 JobMapper#selectByHandlerName
   * （selectOne），库里已有多行时按系统异常。
   */
  private async validateHandlerUnused(manager: EntityManager, handlerName: string, exceptId: bigint | null): Promise<void> {
    const found = await this.repository.selectList(
      manager,
      this.clock,
      (query) => {
        const filtered = byHandlerName(handlerName)(query);
        if (exceptId === null) {
          return filtered;
        }
        const name = param();
        return filtered.andWhere(`j.id <> :${name}`, { [name]: sqlValue(exceptId) });
      },
      2,
    );
    if (exceptId === null && found.length > 1) {
      throw new SystemError('JobMapper#selectByHandlerName 查到多行（TooManyResultsException）');
    }
    if (found.length > 0) {
      throw exception(ErrorCodes.JOB_HANDLER_EXISTS);
    }
  }

  /** 创建、修改的写库事务；集群模式先取各实例共用的行锁，READ COMMITTED 保证锁后读到已提交的结果。 */
  private writeTransaction<T>(work: (tx: EntityManager) => Promise<T>): Promise<T> {
    if (!this.clustered) {
      return this.manager.transaction(work);
    }
    return readCommittedTransaction(this.dataSource, async (tx) => {
      await this.repository.lockJobWrites(tx);
      return work(tx);
    });
  }

  /** Java 按 Bean 名查找 JobHandler；这里只在登记的处理器里找，Java 的「Bean 类型不正确」（1_001_001_007）不会出现。 */
  private validateJobHandlerExists(handlerName: string): void {
    if (!this.scheduler.hasHandler(handlerName)) {
      throw exception(ErrorCodes.JOB_HANDLER_BEAN_NOT_EXISTS);
    }
  }

  /**
   * Quartz scheduleJob/rescheduleJob 先计算第一次触发：没有时抛 SchedulerException（「will never fire」），计算出错时抛
   * 运行时异常，都按系统异常。写库前先算一次以便不写库就失败；调度用写库后 firstFireAfterWrite 重算的结果。
   */
  private validateWillFire(expression: string): FirePlan {
    let first: number | null;
    try {
      first = nextAfter(parseCron(expression), Date.now(), this.scheduler.zoneOffsets());
    } catch (error) {
      if (error instanceof InvalidCronError) {
        throw exception(ErrorCodes.JOB_CRON_EXPRESSION_VALID);
      }
      throw new SystemError(`计算 CRON 表达式 ${JSON.stringify(expression)} 的第一次触发失败`, { cause: error });
    }
    if (first === null) {
      throw new TriggerWillNeverFireError(expression);
    }
    return { expression, first };
  }

  /**
   * 写库之后、提交之前按 Quartz 的方式重算第一次触发：触发器在此刻创建，startTime 为现在，
   * CronTriggerImpl#computeFirstFireTime 取 startTime 前 1 秒之后的第一个时刻（之后已过的由 misfire 立即补触发）。
   * 没有时抛错，调用方的事务回滚。表达式在写库前已校验过，这里不会解析失败。
   */
  private firstFireAfterWrite(expression: string): FirePlan {
    const first = nextAfter(parseCron(expression), Date.now() - 1_000, this.scheduler.zoneOffsets());
    if (first === null) {
      throw new TriggerWillNeverFireError(expression);
    }
    return { expression, first };
  }
}

/** 事务里主动抛出的业务异常与「不再触发」：事务已回滚、没有写入，不用回读。 */
function rolledBack(error: unknown): boolean {
  return error instanceof ServiceException || error instanceof TriggerWillNeverFireError;
}

function validateCronExpression(expression: string): void {
  if (!validCron(expression)) {
    throw exception(ErrorCodes.JOB_CRON_EXPRESSION_VALID);
  }
}

function definitionOf(row: Job): JobDefinition {
  return {
    id: row.id,
    handlerName: row.handlerName,
    handlerParam: row.handlerParam,
    cronExpression: row.cronExpression,
    retryCount: row.retryCount,
    retryInterval: row.retryInterval,
  };
}

function byHandlerName(handlerName: string): JobFilter {
  return (query) => {
    const name = param();
    return query.andWhere(`j.handler_name = :${name}`, { [name]: handlerName });
  };
}

/**
 * 创建写库出错、提交与否不确定时，库里能归属本次写入的行：按写入的各列与创建时间（前后 1 秒）匹配；insertRow 在发出
 * INSERT 前已确定主键时（PostgreSQL 的序列值，MySQL 的显式编号）再比较这个主键。请求里的 id 在 PostgreSQL 上被序列值覆盖，
 * 不能用它比较（修订前按请求 id 重读，已提交的行查不到、不调度）。锁内查重时没有同名处理器的未删除任务，同一进程不会另有
 * 匹配的行。
 */
function insertedRow(values: Record<string, unknown>, id: bigint | null, clock: ZoneClock, now: Date): JobFilter {
  return (query) => {
    let result = query;
    for (const column of ['handler_name', 'name', 'status', 'cron_expression', 'retry_count', 'retry_interval', 'monitor_timeout', 'handler_param', 'creator']) {
      const value = values[column];
      if (value === undefined || value === null) {
        continue;
      }
      const name = param();
      result = result.andWhere(`j.${column} = :${name}`, { [name]: sqlValue(value) });
    }
    if (id !== null) {
      const name = param();
      result = result.andWhere(`j.id = :${name}`, { [name]: id.toString() });
    }
    const from = param();
    const to = param();
    return result.andWhere(`j.create_time BETWEEN :${from} AND :${to}`, {
      [from]: clock.format(new Date(now.getTime() - 1000)),
      [to]: clock.format(new Date(now.getTime() + 1000)),
    });
  };
}

/**
 * 写入成功后对照 Java 回填自增主键的结果（同 Go db.CheckGeneratedKey）：负数编号写入后，Connector/J 把生成键按
 * BIGINT UNSIGNED 返回，MyBatis 以 Long 读取时越界抛异常。createJob 有事务、随之回滚，这里在写库前按系统异常返回。
 */
function checkGeneratedKey(id: bigint | null): void {
  if (id !== null && id < 0n) {
    throw new SystemError(
      'Error getting generated key or setting result to parameter object. ' +
        `Cause: java.sql.SQLDataException: Value '${BigInt.asUintN(64, id)}' is outside of valid range for type java.lang.Long`,
    );
  }
}

/**
 * 写库返回数据库自己的错误（如主键或唯一键冲突、锁等待超时）：这条语句（或事务的提交）已在服务端失败、没有写入，不用回读。
 * MySQL 为 mysql2 带 errno 与 sqlState、非 fatal 的错误；PostgreSQL 为 pg 的 DatabaseError（服务端 ErrorResponse，带五位
 * SQLSTATE 的 code 与 severity），severity 为 FATAL、PANIC 的是会话被服务端终止，不能确定是否已提交。SQL Server 为 mssql 的
 * RequestError（带服务端错误号 number 与级别 class），级别 20 及以上会断开连接，同样不能确定。连接中断、超时等其它错误回读。
 */
export function notWritten(error: unknown): boolean {
  if (typeof error !== 'object' || error === null) {
    return false;
  }
  const driverError = (error as { driverError?: unknown }).driverError ?? error;
  if (typeof driverError !== 'object' || driverError === null) {
    return false;
  }
  const { errno, sqlState, fatal, severity, code, number, class: level } = driverError as {
    errno?: unknown;
    sqlState?: unknown;
    fatal?: unknown;
    severity?: unknown;
    code?: unknown;
    number?: unknown;
    class?: unknown;
  };
  if (typeof number === 'number' && typeof level === 'number') {
    return level < 20;
  }
  if (typeof errno === 'number' && typeof sqlState === 'string' && fatal !== true) {
    return true;
  }
  return (
    typeof severity === 'string' &&
    severity !== 'FATAL' &&
    severity !== 'PANIC' &&
    typeof code === 'string' &&
    /^[0-9A-Z]{5}$/.test(code)
  );
}
