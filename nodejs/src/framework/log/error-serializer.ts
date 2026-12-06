/**
 * 日志里 `err` 字段的序列化。pino 自带的序列化器会输出错误对象的全部可枚举字段，TypeORM 的 QueryFailedError
 * 因此会带出 `query`、`parameters`（绑定值）和 `driverError`，mysql2 的错误还带插值后的 `sql` 与 `sqlMessage`。
 * 这里只输出白名单字段：类型、脱敏后的消息、错误码、堆栈调用帧和有限层数的 cause。
 */

const MAX_MESSAGE_LENGTH = 512;
const MAX_STACK_FRAMES = 30;
const MAX_CAUSE_DEPTH = 3;
const MAX_AGGREGATED = 5;

/** 数据库驱动错误的消息原样带出数据（如 `Duplicate entry 'xxx' for key ...`），只保留错误码。 */
export const OMITTED_DATABASE_MESSAGE = '[已省略数据库错误原文]';

export interface SerializedError {
  type: string;
  message?: string;
  code?: string | number;
  errno?: number;
  sqlState?: string;
  stack?: string;
  cause?: SerializedError;
  errors?: SerializedError[];
}

export function serializeError(value: unknown): SerializedError {
  return serialize(value, 0);
}

function serialize(value: unknown, depth: number): SerializedError {
  if (!(value instanceof Error)) {
    return { type: typeName(value) };
  }
  const fields = value as unknown as Record<string, unknown>;
  const result: SerializedError = { type: typeName(value) };
  result.message = isDatabaseError(fields) ? OMITTED_DATABASE_MESSAGE : redactText(value.message, MAX_MESSAGE_LENGTH);
  const code = fields.code;
  if (typeof code === 'string' || typeof code === 'number') {
    result.code = typeof code === 'string' ? redactText(code, 64) : code;
  }
  if (typeof fields.errno === 'number') {
    result.errno = fields.errno;
  }
  if (typeof fields.sqlState === 'string') {
    result.sqlState = redactText(fields.sqlState, 16);
  }
  const stack = stackFrames(value.stack);
  if (stack !== undefined) {
    result.stack = stack;
  }
  if (depth < MAX_CAUSE_DEPTH) {
    if (value.cause !== undefined) {
      result.cause = serialize(value.cause, depth + 1);
    }
    if (value instanceof AggregateError && Array.isArray(value.errors)) {
      result.errors = (value.errors as unknown[]).slice(0, MAX_AGGREGATED).map((item) => serialize(item, depth + 1));
    }
  }
  return result;
}

/**
 * TypeORM 的 QueryFailedError 带 `query`、`parameters`、`driverError`；mysql2 的错误带 `sql`、`sqlMessage`、`sqlState`。
 * 只要出现其中之一就按数据库错误处理。
 */
function isDatabaseError(fields: Record<string, unknown>): boolean {
  return ['driverError', 'parameters', 'query', 'sql', 'sqlMessage', 'sqlState'].some((key) => key in fields);
}

function typeName(value: unknown): string {
  if (value === null) {
    return 'null';
  }
  if (typeof value !== 'object' && typeof value !== 'function') {
    return typeof value;
  }
  const name = (value as { constructor?: { name?: unknown } }).constructor?.name;
  return typeof name === 'string' && name !== '' ? redactText(name, 64) : 'Object';
}

/** 单引号、双引号里的字面量换成 `?`，截断过长内容。 */
export function redactText(text: string, maxLength: number): string {
  const redacted = text.replace(/'(?:[^'\\]|\\.)*'/g, "'?'").replace(/"(?:[^"\\]|\\.)*"/g, '"?"');
  return redacted.length > maxLength ? `${redacted.slice(0, maxLength)}…` : redacted;
}

/** 堆栈第一行起是消息（可能跨多行），只保留 `at ...` 调用帧。 */
export function stackFrames(stack: string | undefined): string | undefined {
  if (typeof stack !== 'string') {
    return undefined;
  }
  const frames = stack
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.startsWith('at '))
    .slice(0, MAX_STACK_FRAMES);
  return frames.length === 0 ? undefined : frames.map((line) => `    ${redactText(line, 512)}`).join('\n');
}
