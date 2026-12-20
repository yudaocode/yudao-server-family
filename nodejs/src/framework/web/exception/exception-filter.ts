/**
 * 全局异常过滤器（Java GlobalExceptionHandler）与响应转换拦截器。
 */
import {
  type ArgumentsHost,
  type CallHandler,
  Catch,
  type ExceptionFilter,
  type ExecutionContext,
  HttpException,
  Injectable,
  type NestInterceptor,
  NotFoundException,
} from '@nestjs/common';
import type { Request, Response } from 'express';
import { map, type Observable } from 'rxjs';

import { recordResult } from '../api-log.js';
import { writeError } from '../respond.js';
import { handleUnmatchedRoute } from '../security-guard.js';
import { toWire } from '../wire.js';

/** 守卫、参数绑定、处理函数抛出的错误统一转成 CommonResult（HTTP 200）。 */
@Catch()
export class GlobalExceptionFilter implements ExceptionFilter {
  catch(error: unknown, host: ArgumentsHost): void {
    const http = host.switchToHttp();
    const request = http.getRequest<Request>();
    const response = http.getResponse<Response>();
    if (error instanceof NotFoundException && isRouteNotFound(error)) {
      void handleUnmatchedRoute(request, response);
      return;
    }
    if (error instanceof HttpException) {
      // 本实现不主动抛 Nest 的 HttpException；出现时按系统异常处理并记录原因
      writeError(request, response, new Error(`未预期的 HttpException ${error.getStatus()}: ${error.message}`));
      return;
    }
    writeError(request, response, error);
  }
}

/** Nest 的未匹配路由处理器抛出的 NotFoundException（RoutesResolver#registerNotFoundHandler：`Cannot {METHOD} {url}`）。 */
function isRouteNotFound(error: NotFoundException): boolean {
  return /^Cannot [A-Z]+ /.test(error.message);
}

/**
 * 处理函数的返回值转成线格式（bigint、Date、undefined）。返回 CommonResult 时记下结果码供访问日志使用
 * （GlobalResponseBodyHandler#beforeBodyWrite）。
 */
@Injectable()
export class WireInterceptor implements NestInterceptor {
  intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> {
    const request = context.switchToHttp().getRequest<Request>();
    return next.handle().pipe(
      map((value: unknown) => {
        recordResult(request, value);
        return toWire(value);
      }),
    );
  }
}
