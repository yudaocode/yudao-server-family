/**
 * 错误日志里异常相关的列（GlobalExceptionHandler#buildExceptionLog）。JavaScript 没有 Java 的异常类与栈元素，按下面的约定填写：
 *   - exception_name：错误对象的构造函数名（如 `SystemError`、`TypeError`；抛出的不是对象时为 typeof 首字母大写）；
 *   - exception_message：`构造函数名: 错误文本`（hutool ExceptionUtil#getMessage 的格式），root_cause 取 `cause` 链的最后一个；
 *   - exception_stack_trace：`构造函数名: 文本` 加 `\tat 帧` 的 V8 调用栈（`Caused by:` 接上 cause 链），按 hutool
 *     stacktraceToString 截到 3000 个 UTF-16 码元（不加省略号）；
 *   - class/file/method/line：V8 调用栈的第一帧（Java StackTraceElement[0]）：`类.方法` 拆成类名与方法名，没有类名时
 *     类名为空串；文件取文件名（不含目录），行号取帧上的行。
 * 调用栈的帧只写文件名、行与列，不带部署目录（Java 的栈元素同样只有文件名）。SyntaxError（请求体 `JSON.parse` 失败）的
 * 消息带一段请求体原文，按应用日志的规则只留出错位置（Java 的 Jackson 消息默认不带原文）。
 */
import { syntaxSummary } from '../common/exception/error-serializer.js';
import { replaceLoneSurrogates } from './java-json.js';

export interface ExceptionColumns {
  readonly name: string;
  readonly message: string;
  readonly rootCauseMessage: string;
  readonly stackTrace: string;
  readonly className: string;
  readonly fileName: string;
  readonly methodName: string;
  readonly lineNumber: number;
}

const STACK_TRACE_MAX_LENGTH = 3000;
/** cause 链最多展开的层数（防止环）。 */
const MAX_CAUSE_DEPTH = 32;

/** 抛出值的类型名（Class#getName 的对应）。 */
function typeName(value: unknown): string {
  if (value === null) {
    return 'null';
  }
  if (typeof value === 'object' || typeof value === 'function') {
    const name = (value as { constructor?: { name?: unknown } }).constructor?.name;
    return typeof name === 'string' && name !== '' ? name : 'Object';
  }
  const kind = typeof value;
  return kind.charAt(0).toUpperCase() + kind.slice(1);
}

function messageOf(value: unknown): string {
  if (value instanceof SyntaxError) {
    return syntaxSummary(value.message);
  }
  if (value instanceof Error) {
    return value.message;
  }
  return String(value);
}

function causeOf(value: unknown): unknown {
  return value instanceof Error ? value.cause : undefined;
}

/** hutool ExceptionUtil#getRootCause：cause 链的最后一个。 */
function rootCause(value: unknown): unknown {
  let current = value;
  for (let depth = 0; depth < MAX_CAUSE_DEPTH; depth++) {
    const next = causeOf(current);
    if (next === undefined || next === null) {
      break;
    }
    current = next;
  }
  return current;
}

export interface StackFrame {
  /** V8 帧里的函数部分（`类.方法`、`函数`，匿名时为空串）。 */
  readonly function: string;
  /** 帧的位置（文件名:行:列，不含目录；没有行列时为原文的文件名部分）。 */
  readonly location: string;
  readonly file: string;
  readonly line: number;
}

const FRAME_WITH_FUNCTION = /^\s*at (?:async )?(?:new )?(.*?) \((.*)\)$/;
const FRAME_LOCATION_ONLY = /^\s*at (?:async )?(.*)$/;

/** 解析 V8 的一行调用栈；不是帧的行返回 null。 */
export function parseFrame(line: string): StackFrame | null {
  let fn = '';
  let location: string;
  const withFunction = FRAME_WITH_FUNCTION.exec(line);
  if (withFunction !== null) {
    fn = (withFunction[1] ?? '').replace(/ \[as [^\]]*\]$/, '');
    location = withFunction[2] ?? '';
  } else {
    const bare = FRAME_LOCATION_ONLY.exec(line);
    if (bare === null) {
      return null;
    }
    location = bare[1] ?? '';
  }
  const position = /^(.*?):(\d+):(\d+)$/.exec(location);
  const path = position ? (position[1] ?? '') : location;
  const lineNumber = position ? Number(position[2]) : 0;
  const file = path.slice(Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1);
  // 帧的位置只留文件名、行、列，不带部署目录
  const shown = position ? `${file}:${position[2]}:${position[3]}` : file;
  return { function: fn, location: shown, file, line: lineNumber };
}

/** 调用栈开头是创建时的消息（可能跨行、某行又以 `at ` 开头），先整段去掉再取帧。 */
function stackWithoutMessage(value: Error): string {
  const stack = typeof value.stack === 'string' ? value.stack : '';
  const index = value.message === '' ? -1 : stack.indexOf(value.message);
  return index < 0 ? stack : stack.slice(0, index) + stack.slice(index + value.message.length);
}

function framesOf(value: unknown): StackFrame[] {
  const stack = value instanceof Error ? stackWithoutMessage(value) : '';
  return stack
    .split('\n')
    .filter((line) => /^\s+at /.test(line))
    .map(parseFrame)
    .filter((frame): frame is StackFrame => frame !== null);
}

function header(value: unknown): string {
  return `${typeName(value)}: ${messageOf(value)}`;
}

function frameText(frame: StackFrame): string {
  return frame.function === '' ? frame.location : `${frame.function}(${frame.location})`;
}

/** 按 hutool stacktraceToString（Throwable#printStackTrace）的结构输出 V8 调用栈。 */
function stackTraceOf(value: unknown): string {
  const lines: string[] = [];
  let current: unknown = value;
  for (let depth = 0; depth < MAX_CAUSE_DEPTH && current !== undefined && current !== null; depth++) {
    lines.push(depth === 0 ? header(current) : `Caused by: ${header(current)}`);
    for (const frame of framesOf(current)) {
      lines.push(`\tat ${frameText(frame)}`);
    }
    current = causeOf(current);
  }
  return lines.join('\n');
}

/** 拆分 `类.方法`：最后一个点之前是类名；没有点时类名为空串。 */
function splitFunction(fn: string): { className: string; methodName: string } {
  const dot = fn.lastIndexOf('.');
  if (dot < 0) {
    return { className: '', methodName: fn === '' ? '<anonymous>' : fn };
  }
  return { className: fn.slice(0, dot), methodName: fn.slice(dot + 1) };
}

/** 按抛出值生成错误日志的异常列。 */
export function exceptionColumns(error: unknown): ExceptionColumns {
  const name = typeName(error);
  const root = rootCause(error);
  const stackTrace = stackTraceOf(error);
  const top = framesOf(error)[0];
  const { className, methodName } = top === undefined ? { className: '', methodName: '' } : splitFunction(top.function);
  return {
    name,
    message: `${name}: ${messageOf(error)}`,
    rootCauseMessage: `${typeName(root)}: ${messageOf(root)}`,
    stackTrace: stackTrace.length <= STACK_TRACE_MAX_LENGTH
      ? stackTrace
      : replaceLoneSurrogates(stackTrace.slice(0, STACK_TRACE_MAX_LENGTH)),
    className,
    fileName: top?.file ?? '',
    methodName,
    lineNumber: top?.line ?? 0,
  };
}
