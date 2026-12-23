/**
 * 定时任务调度器（对应 Java yudao-spring-boot-starter-job 的 SchedulerManager、JobHandlerInvoker；做法同 Go
 * framework/job/scheduler.go）：默认单实例，集群模式使用 Redis 认领，不读写 qrtz_*，不需要额外的表。
 *
 * - 每个调度中的任务一个计时器，按 Cron 算出下一次触发，到点后异步执行处理器，计时不会被处理器卡住。停机期间
 *   错过的触发不补跑，启动后从下一次有效触发开始。
 * - 到点后先确认计时所属的 entry 仍是该任务当前的调度（未被替换、暂停或删除、未在停止），否则不执行；没有下一次
 *   触发（自然耗尽）或计算出错时，计时结束并移出调度，已被替换的新 entry 不受影响。
 * - 同一处理器同一时刻只执行一次（Java @DisallowConcurrentExecution）：到点时该处理器仍在执行（含重试）则等它结束后
 *   执行，其间错过的各次逐个补上，落后超过 MISFIRE_THRESHOLD_MS 时合并为一次（Quartz 触发器的 BLOCKED 状态与 misfire）；
 *   等待期间任务被暂停、删除或重新调度则不再执行。手动触发同样排队，删除任务（remove）时取消尚未开始的。
 * - 暂停（pause）保留下一次计划时刻，恢复时已过的按同样的规则补上（Quartz resumeTrigger）；保留在内存，重启后不补。
 * - 失败后按重试次数与间隔（毫秒）重试，每次尝试写一条执行日志，execute_index 从 1 递增；手动触发不重试。
 * - 停止时不再触发、不再开始新的尝试（含已到点、尚未写日志的第一次），等正在执行的处理器结束；到期后中止处理器的
 *   signal，再至多等 STOP_GRACE_MS 让响应中止的处理器写完结果。执行日志每次限时 LOG_WRITE_TIMEOUT_MS；
 *   stop 返回后不再开始新的写库（调用方随后关库）。
 *
 * 处理器在事件循环上运行：同步的重计算会卡住全部计时与请求，这类处理器自己放到 worker_threads（nodejs/AGENTS.md
 * 第 9 节）。
 */

import { isDeepStrictEqual } from 'node:util';
import type { RedisClient } from '../redis/redis.js';
import { CLAIM_WINDOW_MS, JobCluster, type LatestJob, type Lease } from './cluster.js';
import { getLogger } from '../config/logger.js';
import { ZoneOffsets } from './calendar.js';
import { type Cron, InvalidCronError, parseCron } from './cron.js';
import { latestUntil, nextAfter } from './cron-next.js';

const logger = getLogger('job');

/** 任务处理器，对应 Java JobHandler。name 是 Java 的 Bean 名（infra_job.handler_name）。 */
export interface JobHandler {
  readonly name: string;
  /**
   * 执行一次。返回的结果写进执行日志；返回 null 时不写（Java updateById 跳过 null，列保持默认的空串）。
   * 抛出的异常按失败记录；signal 在停机到期时中止，处理器应尽快结束。
   */
  execute(param: string | null, signal: AbortSignal): Promise<string | null>;
}

/** 执行日志的写入，对应 Java JobLogFrameworkService（由 infra 实现）。 */
export interface JobLogWriter {
  createJobLog(
    jobId: bigint,
    beginTime: Date,
    handlerName: string,
    handlerParam: string | null,
    executeIndex: number,
  ): Promise<bigint>;
  updateJobLogResult(logId: bigint, endTime: Date, duration: number, success: boolean, result: string | null): Promise<void>;
}

/** 调度用到的任务定义（infra_job 一行）。 */
export interface JobDefinition {
  id: bigint;
  handlerName: string;
  handlerParam: string | null;
  cronExpression: string;
  retryCount: number;
  /** 毫秒。 */
  retryInterval: number;
}

/** 每次写执行日志（创建与记结果）的时限。 */
const LOG_WRITE_TIMEOUT_MS = 10_000;
/** stop 到期中止处理器之后，再等处理器结束、写完执行日志的时限。 */
const STOP_GRACE_MS = 3_000;
/** 触发落后超过它时合并为一次（Java application.yaml 的 org.quartz.jobStore.misfireThreshold）。 */
const MISFIRE_THRESHOLD_MS = 60_000;
/** 等锁、请求失败时再次请求 Redis 的间隔。 */
const CLAIM_RETRY_MS = 200;
/** setTimeout 的最大延迟（2^31 - 1 毫秒），更远的触发分段等待。 */
const MAX_TIMER_DELAY_MS = 2_147_483_647;

interface Entry {
  definition: JobDefinition;
  cron: Cron;
  /** 下一次计划时刻：等上次执行结束时已过，执行后才推进。 */
  next: number;
  /** 集群模式：不晚于它的计划时刻是等锁或任务暂停造成的，不算迟到。 */
  overdue: number;
  timer: NodeJS.Timeout | null;
  stopped: boolean;
}

/** 暂停的任务；next 为 null 表示没有下一次触发。 */
interface Paused {
  cronExpression: string;
  next: number | null;
}

/** 集群模式的一次 Cron 触发。 */
interface Fire {
  entry: Entry;
  at: number;
}

interface PendingTrigger {
  cancelled: boolean;
}

export class JobScheduler {
  private readonly handlers = new Map<string, JobHandler>();
  private readonly zone: ZoneOffsets;
  private readonly entries = new Map<bigint, Entry>();
  private readonly paused = new Map<bigint, Paused>();
  /** 正在执行（含重试）的处理器名。 */
  private readonly busy = new Set<string>();
  /** 按处理器名排队等待的执行：取得处理器时以 true 调用，停止时以 false 调用。 */
  private readonly waiters = new Map<string, ((acquired: boolean) => void)[]>();
  /** 按任务编号：排队中、尚未开始的手动触发。 */
  private readonly pending = new Map<bigint, Set<PendingTrigger>>();
  /** 执行中与排队中的触发。 */
  private readonly running = new Set<Promise<void>>();
  /** 处理器的 signal，stop 到期时中止。 */
  private readonly handlerAbort = new AbortController();
  /** standby 时中止：重试等待随即结束。 */
  private readonly standbyAbort = new AbortController();
  private cluster?: JobCluster;
  /** 按任务编号：表达式不能解析、没有下一次触发或计算出错而不再调度的定义，定义不变就不必重算。 */
  private readonly settled = new Map<bigint, JobDefinition>();

  enableCluster(redis: RedisClient, latest: LatestJob, refresh: () => Promise<number>): void {
    this.cluster = new JobCluster(redis, latest);
    const poll = () => {
      this.track(refresh().then(() => undefined).finally(() => {
        if (!this.stopping) timer = setTimeout(poll, 1000).unref();
      }));
    };
    let timer = setTimeout(poll, 1000).unref();
    this.standbyAbort.signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
  }

  /** 该定义已在调度中，或已判定不再触发：集群轮询时不必重新调度。 */
  matches(definition: JobDefinition): boolean {
    const known = this.entries.get(definition.id)?.definition ?? this.settled.get(definition.id);
    return isDeepStrictEqual(known, definition);
  }

  private stopping = false;
  /** stop 返回后为 true：不再开始新的执行日志写入。 */
  private closed = false;

  /**
   * @param timeZone Cron 换算的时区（YUDAO_TIME_ZONE）
   */
  constructor(
    private readonly logs: JobLogWriter,
    readonly timeZone: string,
    handlers: readonly JobHandler[] = [],
  ) {
    this.zone = ZoneOffsets.of(timeZone);
    this.register(...handlers);
  }

  /** 登记处理器（重名时后者覆盖）。只在装配阶段、开始调度之前调用。 */
  register(...handlers: JobHandler[]): void {
    for (const handler of handlers) {
      this.handlers.set(handler.name, handler);
    }
  }

  /** 处理器是否已登记（Java 按 Bean 名查找 JobHandler）。 */
  hasHandler(name: string): boolean {
    return this.handlers.has(name);
  }

  /** Cron 换算的时区偏移。 */
  zoneOffsets(): ZoneOffsets {
    return this.zone;
  }

  /**
   * 按 definition 替换该任务的调度，返回是否在调度中：表达式不能解析、没有下一次触发或计算出错时只停止旧的调度、
   * 不登记。正在执行的处理器与排队中的手动触发不受影响。
   *
   * 暂停的任务从暂停时的下一次计划时刻继续。集群模式下由处理恢复请求的实例（takeover）补上已过的，其它实例从当前时刻起算；
   * 该实例还没轮询到暂停时，任务仍在调度，同样从原来的计划时刻继续。
   */
  schedule(definition: JobDefinition, takeover = false): boolean {
    const { id, cronExpression } = definition;
    if (takeover && this.entries.get(id)?.definition.cronExpression === cronExpression) {
      this.pause(definition);
    }
    const paused = this.paused.get(id);
    if (paused?.cronExpression === cronExpression && paused.next !== null && (!this.cluster || takeover)) {
      return this.replace(definition, parseCron(cronExpression), paused.next, Date.now());
    }
    let cron: Cron;
    try {
      cron = parseCron(definition.cronExpression);
    } catch (error) {
      if (!(error instanceof InvalidCronError)) {
        throw error;
      }
      return this.replace(definition, null, null);
    }
    let first: number | null;
    try {
      first = nextAfter(cron, Date.now(), this.zone);
    } catch (error) {
      this.settle(definition);
      logger.error({ jobId: String(definition.id), err: error }, '定时任务计算第一次触发时间失败，不调度');
      return false;
    }
    return this.replace(definition, cron, first);
  }

  /**
   * 同 schedule，但第一次触发用调用方先算好的 first（任务创建、修改在写库之前按同一表达式算出，对应 Quartz 加入调度
   * 时存进触发器的下一次触发时间）：first 已过时立即触发，之后的触发见 advance。不会因为写库期间这一时刻已过而跳过
   * 一次性任务的最后一次触发。
   */
  scheduleFirst(definition: JobDefinition, first: number): boolean {
    let cron: Cron | null = null;
    try {
      cron = parseCron(definition.cronExpression);
    } catch (error) {
      if (!(error instanceof InvalidCronError)) {
        throw error;
      }
    }
    return this.replace(definition, cron, first);
  }

  private replace(
    definition: JobDefinition,
    cron: Cron | null,
    first: number | null,
    overdue = 0,
  ): boolean {
    this.unschedule(definition.id);
    if (this.stopping) {
      return false;
    }
    if (cron === null) {
      this.settle(definition);
      logger.warn({ jobId: String(definition.id), cron: definition.cronExpression }, '定时任务的 CRON 表达式不正确，不调度');
      return false;
    }
    if (first === null) {
      this.settle(definition);
      logger.info({ jobId: String(definition.id) }, '定时任务没有下一次触发时间，不调度');
      return false;
    }
    const entry: Entry = { definition, cron, next: first, overdue, timer: null, stopped: false };
    this.entries.set(definition.id, entry);
    this.arm(entry, first);
    return true;
  }

  /** 暂停该任务，保留下一次计划时刻供恢复时继续；已暂停的不变。正在执行的处理器与排队中的手动触发不受影响。 */
  pause(definition: JobDefinition): void {
    const { id, cronExpression } = definition;
    const entry = this.entries.get(id);
    let paused = this.paused.get(id);
    if (entry?.definition.cronExpression === cronExpression) {
      paused = { cronExpression, next: entry.next };
    } else if (entry || paused?.cronExpression !== cronExpression) {
      paused = { cronExpression, next: this.nextFrom(cronExpression) };
    }
    this.unschedule(id);
    this.paused.set(id, paused!);
  }

  /** 表达式从当前时刻起的下一次触发；不能解析、不再触发或计算出错为 null，恢复时由 schedule 记日志。 */
  private nextFrom(cronExpression: string): number | null {
    try {
      return nextAfter(parseCron(cronExpression), Date.now(), this.zone);
    } catch {
      return null;
    }
  }

  /** 停止该任务的调度，不保留计划时刻；正在执行的处理器与排队中的手动触发不受影响。 */
  unschedule(id: bigint): void {
    this.settled.delete(id);
    this.paused.delete(id);
    const entry = this.entries.get(id);
    if (entry) {
      entry.stopped = true;
      if (entry.timer) {
        clearTimeout(entry.timer);
      }
      this.entries.delete(id);
    }
  }

  /** 移出调度并记住这个定义不会再触发。 */
  private settle(definition: JobDefinition): void {
    this.unschedule(definition.id);
    this.settled.set(definition.id, definition);
  }

  /**
   * 任务已删除：停止调度，并取消它排队中、尚未开始的手动触发（Java deleteJob 连同任务的触发器一起删除）。
   * 正在执行的处理器不受影响。
   */
  remove(id: bigint): void {
    this.unschedule(id);
    for (const pending of this.pending.get(id) ?? []) {
      pending.cancelled = true;
    }
    this.pending.delete(id);
  }

  /** 调度中的任务编号，升序。 */
  scheduledIds(): bigint[] {
    return [...this.entries.keys()].sort(compareBigInt);
  }

  /** 调度中、暂停、不再触发或有排队中手动触发的任务编号，升序（「同步」据此找出库里已没有的任务）。 */
  knownIds(): bigint[] {
    return [
      ...new Set([...this.entries.keys(), ...this.paused.keys(), ...this.settled.keys(), ...this.pending.keys()]),
    ].sort(compareBigInt);
  }

  /** 计时：到 at 时触发；超过 setTimeout 上限的分段等待。 */
  private arm(entry: Entry, at: number): void {
    entry.next = at;
    const delay = at - Date.now();
    if (delay > MAX_TIMER_DELAY_MS) {
      entry.timer = setTimeout(() => this.arm(entry, at), MAX_TIMER_DELAY_MS);
    } else {
      entry.timer = setTimeout(() => this.onTimer(entry, at), Math.max(0, delay));
    }
    entry.timer.unref();
  }

  /** entry 仍是该任务当前的调度：未被替换、暂停或删除，未在停止。 */
  private isCurrent(entry: Entry): boolean {
    return !entry.stopped && !this.stopping && this.entries.get(entry.definition.id) === entry;
  }

  private onTimer(entry: Entry, at: number): void {
    entry.timer = null;
    if (!this.isCurrent(entry)) {
      return;
    }
    this.track(this.cluster ? this.runCluster(this.cluster, entry.definition, { entry, at }) : this.runScheduled(entry, at));
  }

  /**
   * at 的触发开始执行（或确定不由本实例执行）后安排下一次：从 at 推算，已过的随即触发；at 落后超过 MISFIRE_THRESHOLD_MS，或
   * 已放弃（missed）时从当前时刻推算。
   */
  private advance(entry: Entry, at: number, missed = false): void {
    if (!this.isCurrent(entry)) {
      return;
    }
    const now = Date.now();
    let next: number | null;
    try {
      next = nextAfter(entry.cron, missed || at < now - MISFIRE_THRESHOLD_MS ? Math.max(now, at) : at, this.zone);
    } catch (error) {
      logger.error({ jobId: String(entry.definition.id), err: error }, '定时任务计算下一次触发时间失败，停止调度');
      this.settle(entry.definition);
      return;
    }
    if (next === null) {
      logger.info({ jobId: String(entry.definition.id) }, '定时任务没有下一次触发时间，停止调度');
      this.settle(entry.definition);
      return;
    }
    this.arm(entry, next);
  }

  /** 本地模式的 Cron 触发：处理器仍在执行时排队，轮到时任务的调度没有变化才执行。 */
  private async runScheduled(entry: Entry, at: number): Promise<void> {
    const { definition } = entry;
    if (!(await this.acquire(definition.handlerName))) {
      return;
    }
    try {
      if (this.isCurrent(entry)) {
        this.advance(entry, at);
        await this.execute(definition, definition.retryCount, definition.retryInterval);
      }
    } finally {
      this.release(definition.handlerName);
    }
  }

  /**
   * 「执行一次」：后台执行一次、不重试（SchedulerManager#triggerJob 不带重试参数），与同一处理器的其它执行串行；
   * 立即返回，不等待结果。停止中时什么也不做；排队期间任务被 remove 或调度器停止时不再执行。
   */
  trigger(definition: JobDefinition): void {
    if (this.stopping) {
      return;
    }
    if (this.cluster) {
      this.track(this.runCluster(this.cluster, definition));
      return;
    }
    const pending: PendingTrigger = { cancelled: false };
    let queued = this.pending.get(definition.id);
    if (!queued) {
      queued = new Set();
      this.pending.set(definition.id, queued);
    }
    queued.add(pending);
    this.track(this.runTriggered(definition, pending));
  }

  /** 集群模式的一次执行：认领后按库复核再执行。没有 fire 的是手动触发。 */
  private async runCluster(cluster: JobCluster, definition: JobDefinition, fire?: Fire): Promise<void> {
    const lease = cluster.lease(definition);
    let result: Awaited<ReturnType<JobScheduler['claim']>>;
    try {
      result = await this.claim(lease, definition, fire);
    } catch (error) {
      if (fire) this.advance(fire.entry, fire.at, true);
      await lease.release().catch(() => undefined); // 可能已取得锁，只是没有收到应答
      throw error;
    }
    if (result !== 'ok') {
      if (fire) this.passOver(fire, result);
      return;
    }
    try {
      const latest = await this.confirm(cluster, lease, definition, fire);
      if (latest !== null) {
        await this.execute(latest, fire ? latest.retryCount : 0, latest.retryInterval, lease);
      }
    } finally {
      await lease.release();
    }
  }

  /** 本次不由本实例执行：安排下一次。等锁期间积压已被其它实例合并执行的，直接看最近的计划时刻，不逐个认领。 */
  private passOver({ entry, at }: Fire, result: 'duplicate' | 'skipped' | 'missed'): void {
    const latest = result === 'duplicate' ? this.mergeMissed(entry.cron, at) : at;
    if (latest > at && this.isCurrent(entry)) {
      entry.overdue = latest;
      this.arm(entry, latest);
    } else {
      this.advance(entry, at, result === 'missed');
    }
  }

  /** at 落后超过 MISFIRE_THRESHOLD_MS 时，积压合并为一次：取当前时刻之前的最后一个计划时刻。 */
  private mergeMissed(cron: Cron, at: number): number {
    const now = Date.now();
    if (at >= now - MISFIRE_THRESHOLD_MS) {
      return at;
    }
    try {
      return latestUntil(cron, at, now, this.zone);
    } catch {
      return at; // 计算出错由 advance 记日志
    }
  }

  /**
   * 认领后按库复核，登记计划时刻并返回应执行的定义。任务已在其它实例暂停时不登记，保留这一次，恢复后再执行；已删除的由轮询
   * 清掉。
   */
  private async confirm(
    cluster: JobCluster,
    lease: Lease,
    definition: JobDefinition,
    fire?: Fire,
  ): Promise<JobDefinition | null> {
    if (!fire) {
      return cluster.latest(definition, true);
    }
    const { entry } = fire;
    let at = fire.at;
    try {
      const latest = await cluster.latest(definition, false);
      if (latest === null) {
        if (this.isCurrent(entry)) this.pause(definition);
        return null;
      }
      if (!this.coversFire(definition, latest, at)) {
        return null;
      }
      if (latest.cronExpression === definition.cronExpression) {
        at = this.mergeMissed(entry.cron, at);
      }
      if (!(await this.retry(() => lease.mark(at)))) {
        logger.warn({ jobId: String(definition.id), handler: definition.handlerName }, '定时任务失去租约，不执行本次触发');
        return null;
      }
      return latest;
    } finally {
      this.advance(entry, at);
    }
  }

  /**
   * 认领一次执行。忙锁时等锁释放（不占锁），等待期间任务被暂停、删除或重新调度则不再认领；等过锁的，含其间到点的后续各次，不算
   * 迟到。
   *
   * 本机时钟快于 Redis 时认领「尚早」，按 Redis 给出的差值等到点再认领，合计不超过 CLAIM_WINDOW_MS；超过或已迟到（missed）的
   * 放弃本次并记警告。
   */
  private async claim(
    lease: Lease,
    definition: JobDefinition,
    fire?: Fire,
  ): Promise<'ok' | 'duplicate' | 'skipped' | 'missed'> {
    const job = { jobId: String(definition.id), handler: definition.handlerName };
    let aheadMs = 0;
    while (fire ? this.isCurrent(fire.entry) : !this.stopping) {
      const result = await this.retry(() => lease.claim(fire?.at ?? null, fire !== undefined && fire.at <= fire.entry.overdue));
      if (result === 'ok' || result === 'duplicate') {
        return result;
      }
      if (typeof result === 'number') {
        aheadMs += result;
        if (aheadMs > CLAIM_WINDOW_MS) {
          logger.warn({ ...job, aheadMs }, '本机时钟比 Redis 快太多，跳过本次触发');
          return 'skipped';
        }
        if (!(await this.sleep(result))) return 'skipped';
        continue;
      }
      if (result === 'late') {
        logger.warn(job, '计划时刻已超出认领窗口，跳过本次触发');
        return 'missed';
      }
      if (fire) fire.entry.overdue = Date.now();
      if (!(await this.sleep(CLAIM_RETRY_MS))) return 'skipped';
    }
    return 'skipped';
  }

  /** 请求 Redis 没有应答时重发（认领、登记与执行前的确认都可以重发）；连续失败超过 CLAIM_WINDOW_MS，或在停止时，抛出错误。 */
  private async retry<T>(call: () => Promise<T>): Promise<T> {
    const since = Date.now();
    for (;;) {
      try {
        return await call();
      } catch (error) {
        if (Date.now() - since >= CLAIM_WINDOW_MS || !(await this.sleep(CLAIM_RETRY_MS))) throw error;
      }
    }
  }

  /**
   * 认领之后才发现任务已被其它实例修改：新定义仍在这一刻触发时由本次按新定义执行，否则不登记、由已更新的实例按新定义执行。
   * 处理器名改了的，锁与计划时刻都换了键，同样由已更新的实例执行。
   */
  private coversFire(claimed: JobDefinition, latest: JobDefinition, at: number): boolean {
    if (latest.handlerName !== claimed.handlerName) {
      return false;
    }
    if (latest.cronExpression === claimed.cronExpression) {
      return true;
    }
    try {
      return nextAfter(parseCron(latest.cronExpression), at - 1_000, this.zone) === at;
    } catch {
      return false; // 新表达式不能解析或计算出错：不触发，由轮询记日志
    }
  }

  private async runTriggered(definition: JobDefinition, pending: PendingTrigger): Promise<void> {
    const acquired = await this.acquire(definition.handlerName);
    const startable = this.dequeue(definition.id, pending);
    if (!acquired) {
      return;
    }
    try {
      if (startable) {
        await this.execute(definition, 0, 0);
      }
    } finally {
      this.release(definition.handlerName);
    }
  }

  /** 取得处理器：空闲时立即取得，否则排队；停止时以 false 结束。 */
  private acquire(handlerName: string): Promise<boolean> {
    if (!this.busy.has(handlerName)) {
      this.busy.add(handlerName);
      return Promise.resolve(true);
    }
    return new Promise((resolve) => {
      let queue = this.waiters.get(handlerName);
      if (!queue) {
        queue = [];
        this.waiters.set(handlerName, queue);
      }
      queue.push(resolve);
    });
  }

  /** 释放处理器：有排队的执行时直接交给下一个。 */
  private release(handlerName: string): void {
    const queue = this.waiters.get(handlerName);
    const next = queue?.shift();
    if (queue && queue.length === 0) {
      this.waiters.delete(handlerName);
    }
    if (next) {
      next(true);
    } else {
      this.busy.delete(handlerName);
    }
  }

  /** 排队结束（已取得处理器或调度器停止）：移出排队记录，返回是否仍可开始（未被 remove 取消、未在停止）。 */
  private dequeue(id: bigint, pending: PendingTrigger): boolean {
    const queued = this.pending.get(id);
    if (queued) {
      queued.delete(pending);
      if (queued.size === 0) {
        this.pending.delete(id);
      }
    }
    return !pending.cancelled && !this.stopping;
  }

  private track(promise: Promise<void>): void {
    const tracked = promise.catch((error: unknown) => {
      logger.error({ err: error }, '定时任务执行出现未处理的异常');
    });
    this.running.add(tracked);
    void tracked.finally(() => this.running.delete(tracked));
  }

  /**
   * JobHandlerInvoker#executeInternal 与 handleException：每次尝试先写 RUNNING 日志再执行处理器，写日志失败时
   * 不执行处理器、按失败处理（Java 的 createJobLog 在同一个 try 里）。停止开始后不再开始新的尝试。
   */
  private async execute(definition: JobDefinition, retryCount: number, retryInterval: number, lease?: Lease): Promise<void> {
    const signal = lease ? AbortSignal.any([this.handlerAbort.signal, lease.signal]) : this.handlerAbort.signal;
    for (let refireCount = 0; ; refireCount++) {
      if (this.stopping || signal.aborted) return;
      const success = await this.attempt(definition, refireCount + 1, signal, lease);
      if (success || refireCount >= retryCount) {
        return;
      }
      if (retryInterval > 0 && !(await this.sleep(retryInterval, lease?.signal))) {
        return;
      }
    }
  }

  /** 等待 millis；standby 时提前以 false 结束。 */
  private sleep(millis: number, lost?: AbortSignal): Promise<boolean> {
    const signal = lost ? AbortSignal.any([lost, this.standbyAbort.signal]) : this.standbyAbort.signal;
    if (signal.aborted) {
      return Promise.resolve(false);
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        signal.removeEventListener('abort', onAbort);
        resolve(true);
      }, millis);
      const onAbort = (): void => {
        clearTimeout(timer);
        resolve(false);
      };
      signal.addEventListener('abort', onAbort, { once: true });
    });
  }

  private async attempt(definition: JobDefinition, executeIndex: number, signal: AbortSignal, lease?: Lease): Promise<boolean> {
    const jobId = String(definition.id);
    const begin = new Date();
    let logId: bigint | null = null;
    let result: string | null = null;
    let failure: unknown = null;
    try {
      logId = await this.writeLog(() =>
        this.logs.createJobLog(definition.id, begin, definition.handlerName, definition.handlerParam, executeIndex),
      );
    } catch (error) {
      logger.error({ jobId, err: error }, '创建定时任务日志失败');
      failure = error;
    }
    if (logId !== null) {
      // 写日志期间停止已到期（处理器的 signal 已中止）：不再开始处理器，按失败记结果
      if (signal.aborted) {
        failure = new Error('调度器已停止');
      } else {
        try {
          // 计划时刻已登记，其它实例不会再执行：没有应答时先重发，一直没有应答才按失锁处理
          if (lease && !(await this.retry(() => lease.extend()).catch(() => lease.renew()))) {
            throw new Error('定时任务失去租约');
          }
          result = await this.invoke(definition, signal);
        } catch (error) {
          failure = error;
        }
      }
    }
    const end = new Date();
    const success = failure === null;
    if (!success) {
      result = rootCauseMessage(failure);
      // 根因文本只写进执行日志；运行日志的 err 经白名单序列化（nodejs/AGENTS.md 第 9 节），不另记原文
      logger.warn({ jobId, handler: definition.handlerName, executeIndex, err: failure }, '定时任务执行失败');
    }
    if (logId !== null) {
      const id = logId;
      try {
        await this.writeLog(() =>
          this.logs.updateJobLogResult(id, end, end.getTime() - begin.getTime(), success, result),
        );
      } catch (error) {
        logger.error({ jobId, logId: String(id), success, err: error }, '记录定时任务执行日志失败');
      }
    }
    return success;
  }

  /** 写执行日志：限时 LOG_WRITE_TIMEOUT_MS（超时只是不再等待，语句可能仍会完成）；stop 返回后不再开始。 */
  private async writeLog<T>(write: () => Promise<T>): Promise<T> {
    if (this.closed) {
      throw new Error('调度器已停止，不再写执行日志');
    }
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error('写执行日志超时')), LOG_WRITE_TIMEOUT_MS);
    });
    try {
      return await Promise.race([write(), timeout]);
    } finally {
      clearTimeout(timer);
    }
  }

  /** 执行处理器；未登记时同 Java applicationContext.getBean 的异常。 */
  private async invoke(definition: JobDefinition, signal: AbortSignal): Promise<string | null> {
    const handler = this.handlers.get(definition.handlerName);
    if (!handler) {
      throw new Error(`NoSuchBeanDefinitionException: No bean named '${definition.handlerName}' available`);
    }
    return handler.execute(definition.handlerParam, signal);
  }

  /**
   * 停止接受触发（stop 的第一步，不等待）：此后不再触发、不再开始新的尝试，重试等待与排队的触发立即结束，调度
   * 全部移除、schedule 不再登记；正在执行的处理器继续，由随后的 stop 等待。应用停机时先于 HTTP 排空调用，对应
   * Spring 先停 SchedulerFactoryBean（Quartz standby）、再优雅关闭 Web 服务器的顺序。可重复调用。
   */
  standby(): void {
    if (!this.stopping) {
      this.stopping = true;
      this.standbyAbort.abort();
      for (const [handlerName, queue] of this.waiters) {
        this.waiters.delete(handlerName);
        for (const resolve of queue) {
          resolve(false);
        }
      }
    }
    for (const id of [...this.entries.keys()]) {
      this.unschedule(id);
    }
  }

  /**
   * 停止调度：standby 后等正在执行的处理器结束并返回 true。超过 timeoutMs 时中止处理器的 signal（协作取消），再至多
   * 等 STOP_GRACE_MS 让响应中止的处理器写完执行日志，返回 false；仍不结束的处理器不再等待，之后不再开始新的写库。
   */
  async stop(timeoutMs: number): Promise<boolean> {
    this.standby();
    try {
      if (await this.waitRunning(timeoutMs)) {
        return true;
      }
      this.handlerAbort.abort();
      if (!(await this.waitRunning(STOP_GRACE_MS))) {
        logger.warn({}, '停止调度：中止后仍有处理器未结束，不再等待');
      }
      return false;
    } finally {
      this.handlerAbort.abort();
      this.closed = true;
    }
  }

  private async waitRunning(timeoutMs: number): Promise<boolean> {
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    try {
      for (;;) {
        if (this.running.size === 0) {
          return true;
        }
        const done = await Promise.race([Promise.all([...this.running]).then(() => true), timeout]);
        if (!done) {
          return false;
        }
      }
    } finally {
      clearTimeout(timer);
    }
  }
}

/**
 * 执行日志的结果：沿 cause 取最内层错误的消息（Java getRootCauseMessage 取根因异常的「类简称: 消息」，JS 的错误类名
 * 与 Java 不对应，只取消息，同 Go）；完整的错误只进运行日志。
 */
export function rootCauseMessage(error: unknown): string {
  let current = error;
  for (let depth = 0; depth < 32; depth++) {
    if (current instanceof Error && current.cause !== undefined && current.cause !== null) {
      current = current.cause;
    } else {
      break;
    }
  }
  return current instanceof Error ? current.message : String(current);
}

function compareBigInt(a: bigint, b: bigint): number {
  return a < b ? -1 : a > b ? 1 : 0;
}
