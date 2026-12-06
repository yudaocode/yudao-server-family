/**
 * 应用日志（pino，JSON 行输出到标准输出）。日志只记路径，不带查询串与请求体，不记录令牌、密码等凭据。
 */
import type { LoggerService } from '@nestjs/common';
import { pino, type Logger } from 'pino';

export type LogLevel = 'debug' | 'info' | 'warn' | 'error';

export const LOG_LEVELS: readonly LogLevel[] = ['debug', 'info', 'warn', 'error'];

let root: Logger = pino({ level: 'info', base: undefined, timestamp: pino.stdTimeFunctions.isoTime });
let generation = 0;

/** 进程启动时按配置重建根日志器；之前取到的模块日志器在下一次写日志时切到新的根。 */
export function configureLogger(level: LogLevel): void {
  root = pino({ level, base: undefined, timestamp: pino.stdTimeFunctions.isoTime });
  generation++;
}

/** 启动时「开始监听」一行固定按 INFO 输出，不受日志级别影响，运行入口在任何级别下都能读出随机端口。 */
export function logListening(addr: string): void {
  pino({ level: 'info', base: undefined, timestamp: pino.stdTimeFunctions.isoTime })
    .child({ module: 'startup' })
    .info({ addr }, '开始监听');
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

  error(message: unknown, trace?: string, context?: string): void {
    this.logger.error({ context, trace }, String(message));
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
