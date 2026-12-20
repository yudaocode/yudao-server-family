/**
 * 对应 Java yudao-common 的 ErrorCode、ServiceException、ServiceExceptionUtil 与 GlobalErrorCodeConstants。
 *
 * 业务错误带 Java 的错误码和文案，由 framework/web 的全局过滤器统一转成 HTTP 200 + {code, data, msg}。
 */

/** 错误码，数值与文案与 Java ErrorCode 一致。 */
export interface ErrorCode {
  readonly code: number;
  readonly msg: string;
}

/** Java GlobalErrorCodeConstants，只列出已用到的项。 */
export const GlobalErrorCodes = {
  BAD_REQUEST: { code: 400, msg: '请求参数不正确' },
  UNAUTHORIZED: { code: 401, msg: '账号未登录' },
  FORBIDDEN: { code: 403, msg: '没有该操作权限' },
  NOT_FOUND: { code: 404, msg: '请求未找到' },
  METHOD_NOT_ALLOWED: { code: 405, msg: '请求方法不正确' },
  TOO_MANY_REQUESTS: { code: 429, msg: '请求过于频繁，请稍后重试' },
  INTERNAL_SERVER_ERROR: { code: 500, msg: '系统异常' },
  NOT_IMPLEMENTED: { code: 501, msg: '功能未实现/未开启' },
  REPEATED_REQUESTS: { code: 900, msg: '重复请求，请稍后重试' },
} as const satisfies Record<string, ErrorCode>;

/** 业务异常，对应 Java ServiceException：响应原样返回 code 与 msg。 */
export class ServiceException extends Error {
  constructor(
    readonly code: number,
    msg: string,
  ) {
    super(msg);
    this.name = 'ServiceException';
  }
}

/** ServiceExceptionUtil#doFormat：文案里的 `{}` 依次替换为参数，多余的参数忽略。 */
export function formatMessage(pattern: string, args: readonly unknown[]): string {
  let result = '';
  let rest = pattern;
  for (const arg of args) {
    const index = rest.indexOf('{}');
    if (index < 0) {
      break;
    }
    result += rest.slice(0, index) + String(arg);
    rest = rest.slice(index + 2);
  }
  return result + rest;
}

/** ServiceExceptionUtil.exception(ErrorCode, params...)。 */
export function exception(errorCode: ErrorCode, ...args: unknown[]): ServiceException {
  return new ServiceException(errorCode.code, formatMessage(errorCode.msg, args));
}

/** ServiceExceptionUtil.exception0(code, msg)。 */
export function exception0(code: number, msg: string): ServiceException {
  return new ServiceException(code, msg);
}

/** 参数校验失败（MethodArgumentNotValidException 等）：请求参数不正确:{message}。 */
export function invalidParam(message: string): ServiceException {
  return exception0(GlobalErrorCodes.BAD_REQUEST.code, `请求参数不正确:${message}`);
}

/** MissingServletRequestParameterException：请求参数缺失:{name}。 */
export function missingParam(name: string): ServiceException {
  return exception0(GlobalErrorCodes.BAD_REQUEST.code, `请求参数缺失:${name}`);
}

/** HttpMessageNotReadableException 的类型错误分支：请求参数类型错误[:{detail}]。 */
export function typeMismatch(detail?: string): ServiceException {
  return exception0(GlobalErrorCodes.BAD_REQUEST.code, detail ? `请求参数类型错误:${detail}` : '请求参数类型错误');
}

/** InvalidFormatException：请求参数类型错误:{原值}，原值为空串时仍带冒号。 */
export function invalidFormat(value: string): ServiceException {
  return exception0(GlobalErrorCodes.BAD_REQUEST.code, `请求参数类型错误:${value}`);
}

/** Java 落到 defaultExceptionHandler 的情形（系统异常），带上内部原因，只写日志、不进响应。 */
export class SystemError extends Error {
  constructor(message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = 'SystemError';
  }
}
