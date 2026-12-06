/**
 * 统一 JSON 响应的写出。参数校验失败（400）、未登录（401）、无权限（403）、业务异常与兜底的系统异常（500）
 * 都返回 HTTP 200，错误写在 code 与 msg 里（根规范第 4 节）。
 */
import type { Request, Response } from 'express';

import { GlobalErrorCodes, ServiceException } from '../exception/service-exception.js';
import { getLogger } from '../log/logger.js';
import { error as errorResult, toWire } from './wire.js';

const logger = getLogger('web');

/** 写出 JSON（HTTP 200），值先转成线格式。 */
export function writeJson(response: Response, value: unknown): void {
  response.status(200).type('application/json').send(JSON.stringify(toWire(value)));
}

/**
 * 把错误写成 CommonResult。业务异常原样输出 code、msg；其它异常按系统异常。日志只记路径与错误，不带查询串与请求体。
 * 级别照 Java：未登录 debug（AuthenticationEntryPointImpl）；参数、权限与业务异常 warn（GlobalExceptionHandler 各分支、
 * serviceExceptionHandler）；系统异常 error（defaultExceptionHandler）。
 */
export function writeError(request: Request, response: Response, error: unknown): void {
  if (response.headersSent) {
    logger.error({ path: request.path, err: error }, '响应已开始写出后发生错误');
    response.end();
    return;
  }
  if (error instanceof ServiceException) {
    if (error.code === GlobalErrorCodes.INTERNAL_SERVER_ERROR.code) {
      logger.error({ path: request.path, code: error.code }, error.message);
    } else if (error.code === GlobalErrorCodes.UNAUTHORIZED.code) {
      logger.debug({ path: request.path, code: error.code }, error.message);
    } else {
      logger.warn({ path: request.path, code: error.code }, error.message);
    }
    writeJson(response, errorResult(error.code, error.message));
    return;
  }
  logger.error({ path: request.path, err: error }, '系统异常');
  const { code, msg } = GlobalErrorCodes.INTERNAL_SERVER_ERROR;
  writeJson(response, errorResult(code, msg));
}
