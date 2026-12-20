/**
 * API 访问日志与错误日志的异步写入（Java ApiAccessLogCommonApi#createApiAccessLogAsync、
 * ApiErrorLogCommonApi#createApiErrorLogAsync 的 @Async）：web 层在请求结束或系统异常时组装记录，入队前按服务层规则截断，
 * 由 infra 的日志服务（ApiLogWriter）在请求之外写入；写入失败只记日志，不影响请求。
 *
 * Java 用 Spring 默认的异步线程池（8 个核心线程、无界队列）；这里同时最多 8 个写入、排队上限 10000 条，队列满时丢弃并记
 * 一条警告，避免日志写入拖垮请求（与 Go 相同）。
 */
import type { OnApplicationShutdown } from '@nestjs/common';

import { getLogger } from '../config/logger.js';
import { replaceLoneSurrogates } from './java-json.js';
import { maxLength } from './params.js';

const logger = getLogger('apilog');

/** spring.application.name。 */
export const APPLICATION_NAME = 'yudao-server';

/** infra_api_access_log 的一行（ApiAccessLogCreateReqDTO）。 */
export interface AccessLog {
  readonly traceId: string;
  readonly userId: bigint;
  readonly userType: number;
  readonly applicationName: string;
  readonly requestMethod: string;
  readonly requestUrl: string;
  /** 为 null 时不写（@ApiAccessLog(requestEnable = false)），列为 NULL。 */
  readonly requestParams: string | null;
  readonly userIp: string;
  readonly userAgent: string;
  /** operateModule、operateName、operateType 没有匹配到处理器时为 null（列为 NULL 与默认值 0）。 */
  readonly operateModule: string | null;
  readonly operateName: string | null;
  readonly operateType: number | null;
  readonly beginTime: Date;
  readonly endTime: Date;
  readonly duration: number;
  readonly resultCode: number;
  readonly resultMsg: string;
  /** 写入时的租户：请求的租户编号（与路由是否忽略租户无关），没有时为 0（列默认值）。 */
  readonly tenantId: bigint;
}

/** infra_api_error_log 的一行（ApiErrorLogCreateReqDTO）。 */
export interface ErrorLog {
  readonly traceId: string;
  readonly userId: bigint;
  readonly userType: number;
  readonly applicationName: string;
  readonly requestMethod: string;
  readonly requestUrl: string;
  readonly requestParams: string;
  readonly userIp: string;
  readonly userAgent: string;
  readonly exceptionTime: Date;
  readonly exceptionName: string;
  readonly exceptionMessage: string;
  readonly exceptionRootCauseMessage: string;
  readonly exceptionStackTrace: string;
  readonly exceptionClassName: string;
  readonly exceptionFileName: string;
  readonly exceptionMethodName: string;
  readonly exceptionLineNumber: number;
  /** 发生异常时的登录用户（写 creator、updater），匿名时为 null。 */
  readonly operator: bigint | null;
  readonly tenantId: bigint;
}

/** 写入日志，由 infra 的 API 日志服务实现。收到的记录已在入队前截断（boundedAccessLog、boundedErrorLog），原样写入。 */
export interface ApiLogWriter {
  createAccessLog(log: AccessLog): Promise<void>;
  createErrorLog(log: ErrorLog): Promise<void>;
}

/** 服务层截断的长度（ApiAccessLogDO、ApiErrorLogDO 的 REQUEST_PARAMS_MAX_LENGTH、RESULT_MSG_MAX_LENGTH），按 UTF-16 码元。 */
export const REQUEST_PARAMS_MAX_LENGTH = 8000;
export const RESULT_MSG_MAX_LENGTH = 512;

/** 不截断的列的宽度（varchar 按字符，text 按字节）。 */
const REQUEST_METHOD_WIDTH = 16;
const REQUEST_URL_WIDTH = 255;
const USER_IP_WIDTH = 50;
const USER_AGENT_WIDTH = 512;
const EXCEPTION_NAME_WIDTH = 128;
const LOCATION_WIDTH = 512;
const TEXT_COLUMN_BYTES = 65535;

/** MySQL strict 模式下超宽部分可以截掉（只告警）的字符：utf8mb4 的 space 类，即空格与 \t\n\v\f\r。 */
function isMysqlSpace(char: string): boolean {
  const code = char.charCodeAt(0);
  return code === 0x20 || (code >= 0x09 && code <= 0x0d);
}

/** 超出列宽的部分只有空白时返回前缀，否则返回前缀加超出部分的第一个非空白字符（仍然超宽，写库失败）。 */
function keepOverflow(prefix: string, rest: Iterable<string>): string {
  for (const char of rest) {
    if (!isMysqlSpace(char)) {
      return prefix + char;
    }
  }
  return prefix;
}

/**
 * 按 MySQL varchar（按字符计）的写入结果换成有界值：不超过 width 个字符时原样；超出部分只有空白时 MySQL 截掉并告警、写入前
 * width 个，这里直接留前 width 个；超出部分有其它字符时 MySQL 拒绝写入（与 Java 一致，这条丢失），这里留前 width 个加第一个
 * 非空白字符，仍然超宽被拒。落单的代理项先换成 ?（Connector/J 的写入结果）。
 */
export function boundChars(text: string, width: number): string {
  const chars = Array.from(replaceLoneSurrogates(text));
  if (chars.length <= width) {
    return chars.join('');
  }
  return keepOverflow(chars.slice(0, width).join(''), chars.slice(width));
}

/** 按 MySQL text（按 UTF-8 字节计）的写入结果换成有界值，规则同 boundChars：前缀取不超过 limit 字节的完整字符。 */
export function boundBytes(text: string, limit: number): string {
  const fixed = replaceLoneSurrogates(text);
  if (Buffer.byteLength(fixed, 'utf8') <= limit) {
    return fixed;
  }
  const chars = Array.from(fixed);
  let bytes = 0;
  let end = 0;
  while (end < chars.length) {
    const size = Buffer.byteLength(chars[end] ?? '', 'utf8');
    if (bytes + size > limit) {
      break;
    }
    bytes += size;
    end++;
  }
  return keepOverflow(chars.slice(0, end).join(''), chars.slice(end));
}

/** ApiAccessLogServiceImpl#createApiAccessLog 的截断（request_params 8000、result_msg 512），其余列换成落库结果相同的有界值。 */
export function boundedAccessLog(log: AccessLog): AccessLog {
  return {
    ...log,
    requestParams: log.requestParams === null ? null : maxLength(log.requestParams, REQUEST_PARAMS_MAX_LENGTH),
    resultMsg: maxLength(log.resultMsg, RESULT_MSG_MAX_LENGTH),
    requestMethod: boundChars(log.requestMethod, REQUEST_METHOD_WIDTH),
    requestUrl: boundChars(log.requestUrl, REQUEST_URL_WIDTH),
    userIp: boundChars(log.userIp, USER_IP_WIDTH),
    userAgent: boundChars(log.userAgent, USER_AGENT_WIDTH),
  };
}

/** ApiErrorLogServiceImpl#createApiErrorLog 的截断（request_params 8000），其余列换成落库结果相同的有界值。 */
export function boundedErrorLog(log: ErrorLog): ErrorLog {
  return {
    ...log,
    requestParams: maxLength(log.requestParams, REQUEST_PARAMS_MAX_LENGTH),
    requestMethod: boundChars(log.requestMethod, REQUEST_METHOD_WIDTH),
    requestUrl: boundChars(log.requestUrl, REQUEST_URL_WIDTH),
    userIp: boundChars(log.userIp, USER_IP_WIDTH),
    userAgent: boundChars(log.userAgent, USER_AGENT_WIDTH),
    exceptionName: boundChars(log.exceptionName, EXCEPTION_NAME_WIDTH),
    exceptionClassName: boundChars(log.exceptionClassName, LOCATION_WIDTH),
    exceptionFileName: boundChars(log.exceptionFileName, LOCATION_WIDTH),
    exceptionMethodName: boundChars(log.exceptionMethodName, LOCATION_WIDTH),
    exceptionMessage: boundBytes(log.exceptionMessage, TEXT_COLUMN_BYTES),
    exceptionRootCauseMessage: boundBytes(log.exceptionRootCauseMessage, TEXT_COLUMN_BYTES),
  };
}

const CONCURRENCY = 8;
const QUEUE_CAPACITY = 10_000;
/** 停止时等待队列写完的上限。 */
const CLOSE_TIMEOUT_MS = 10_000;

interface Task {
  readonly kind: 'access' | 'error';
  readonly method: string;
  readonly url: string;
  readonly run: () => Promise<void>;
}

/** 有界队列加固定并发的写入器。 */
export class ApiLogDispatcher implements OnApplicationShutdown {
  private readonly queue: Task[] = [];
  private running = 0;
  private closed = false;
  private idle: Array<() => void> = [];

  constructor(
    private readonly writer: ApiLogWriter,
    private readonly concurrency = CONCURRENCY,
    private readonly capacity = QUEUE_CAPACITY,
  ) {}

  /** 异步写访问日志：入队的是已截断的记录。 */
  submitAccess(log: AccessLog): void {
    const bounded = boundedAccessLog(log);
    this.submit({
      kind: 'access',
      method: bounded.requestMethod,
      url: bounded.requestUrl,
      run: () => this.writer.createAccessLog(bounded),
    });
  }

  /** 异步写错误日志：入队的是已截断的记录。 */
  submitError(log: ErrorLog): void {
    const bounded = boundedErrorLog(log);
    this.submit({
      kind: 'error',
      method: bounded.requestMethod,
      url: bounded.requestUrl,
      run: () => this.writer.createErrorLog(bounded),
    });
  }

  private submit(task: Task): void {
    if (this.closed) {
      return;
    }
    if (this.queue.length >= this.capacity) {
      logger.warn({ kind: task.kind, url: task.url }, 'API 日志写入队列已满，丢弃一条');
      return;
    }
    this.queue.push(task);
    this.pump();
  }

  private pump(): void {
    while (this.running < this.concurrency) {
      const task = this.queue.shift();
      if (task === undefined) {
        break;
      }
      this.running++;
      void this.execute(task);
    }
    if (this.running === 0 && this.queue.length === 0) {
      const waiters = this.idle;
      this.idle = [];
      waiters.forEach((resolve) => resolve());
    }
  }

  private async execute(task: Task): Promise<void> {
    try {
      await task.run();
    } catch (error) {
      const message = task.kind === 'access' ? '写入 API 访问日志失败' : '写入 API 错误日志失败';
      logger.error({ method: task.method, url: task.url, err: error }, message);
    } finally {
      this.running--;
      this.pump();
    }
  }

  /** 停止接收新日志，等待队列写完或超时。 */
  async close(timeoutMs = CLOSE_TIMEOUT_MS): Promise<void> {
    this.closed = true;
    if (this.running === 0 && this.queue.length === 0) {
      return;
    }
    let timer: NodeJS.Timeout | undefined;
    const drained = new Promise<boolean>((resolve) => this.idle.push(() => resolve(true)));
    const timeout = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
      timer.unref();
    });
    const done = await Promise.race([drained, timeout]);
    clearTimeout(timer);
    if (!done) {
      logger.warn({ pending: this.queue.length + this.running }, '停止时 API 日志没有写完');
    }
  }

  /**
   * Nest 先关闭 HTTP 服务（等在途连接结束）再调用 onApplicationShutdown：停机过程中完成的请求的日志仍能入队，之后才停止接收
   * 并等待写完（beforeApplicationShutdown 早于关闭 HTTP 服务，那时停止会丢掉在途请求的日志）。客户端已断开、处理器还在运行的
   * 请求不占连接，不在等待之列。
   */
  onApplicationShutdown(): Promise<void> {
    return this.close();
  }
}
