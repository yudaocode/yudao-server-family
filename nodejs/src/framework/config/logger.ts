/**
 * 应用日志（pino，JSON 行输出到标准输出）。日志只记路径，不带查询串与请求体，不记录令牌、密码等凭据。
 * `err` 字段经 {@link serializeError} 输出白名单字段，不带 SQL、绑定值与驱动错误原文。
 */
import type { LoggerService } from '@nestjs/common';
import { pino, type DestinationStream, type Logger } from 'pino';

import { redactText, serializeError, stackFrames } from '../common/exception/error-serializer.js';

export type LogLevel = 'debug' | 'info' | 'warn' | 'error';

export const LOG_LEVELS: readonly LogLevel[] = ['debug', 'info', 'warn', 'error'];

/** 创建根日志器；`destination` 只给单测捕获输出用。 */
export function createRootLogger(level: LogLevel, destination?: DestinationStream): Logger {
  const options = {
    level,
    base: undefined,
    timestamp: pino.stdTimeFunctions.isoTime,
    serializers: { err: serializeError },
  };
  return destination === undefined ? pino(options) : pino(options, destination);
}

let root: Logger = createRootLogger('info');
let generation = 0;

/** 进程启动时按配置重建根日志器；之前取到的模块日志器在下一次写日志时切到新的根。 */
export function configureLogger(level: LogLevel): void {
  root = createRootLogger(level);
  generation++;
}

/** 启动时「开始监听」一行固定按 INFO 输出，不受日志级别影响，运行入口在任何级别下都能读出随机端口。 */
export function logListening(addr: string): void {
  createRootLogger('info').child({ module: 'startup' }).info({ addr }, '开始监听');
}

type LogMethod = (fields: object, message: string) => void;

export interface AppLogger {
  readonly debug: LogMethod;
  readonly info: LogMethod;
  readonly warn: LogMethod;
  readonly error: LogMethod;
}

/** 模块日志器：带 `module` 字段，可以在模块加载时取得。 */
export function getLogger(module: string): AppLogger {
  let cached: Logger | null = null;
  let cachedGeneration = -1;
  const current = (): Logger => {
    if (cached === null || cachedGeneration !== generation) {
      cached = root.child({ module });
      cachedGeneration = generation;
    }
    return cached;
  };
  return {
    debug: (fields, message) => current().debug(fields, message),
    info: (fields, message) => current().info(fields, message),
    warn: (fields, message) => current().warn(fields, message),
    error: (fields, message) => current().error(fields, message),
  };
}

/** Nest 框架日志的适配：Nest 的启动信息按 debug 记录，警告与错误照常记录。 */
export class NestPinoLogger implements LoggerService {
  private readonly logger = getLogger('nest');

  log(message: unknown, context?: string): void {
    this.logger.debug({ context }, String(message));
  }

  /** Nest 传来的 trace 是带消息的堆栈字符串，与 `err` 一样只留调用帧并脱敏。 */
  error(message: unknown, trace?: string, context?: string): void {
    const frames = typeof trace === 'string' ? stackFrames(trace) : undefined;
    this.logger.error({ context, trace: frames }, redactText(String(message), 512));
  }

  warn(message: unknown, context?: string): void {
    this.logger.warn({ context }, String(message));
  }

  debug(message: unknown, context?: string): void {
    this.logger.debug({ context }, String(message));
  }

  verbose(message: unknown, context?: string): void {
    this.logger.debug({ context }, String(message));
  }
}
