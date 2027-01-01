/**
 * API 访问日志与错误日志在 web 层的挂接点，对应 Java ApiAccessLogFilter（在 TenantContextWebFilter 里层、Spring Security
 * 外层）、ApiAccessLogInterceptor（HANDLER_METHOD）、GlobalResponseBodyHandler（common_result）与
 * GlobalExceptionHandler#createExceptionLog：
 *   - apiLogMiddleware 放在 CORS 之后：/admin-api、/app-api 下的请求结束（响应关闭）时写访问日志；
 *   - markHandler 在守卫通过租户校验后调用（匹配到处理器，进入 Spring MVC）：之后的访问日志带模块、操作名；
 *   - recordResult 在统一响应写出 CommonResult 时调用，只记 Spring MVC 阶段的结果；过滤器直接写出的错误（未登录、租户
 *     校验、令牌类型不符等）不记，访问日志的结果码为 0、提示为空；
 *   - submitErrorLog 在写出系统异常时调用（过滤器与 MVC 阶段都写）。
 */
import type { NextFunction, Request, RequestHandler, Response } from 'express';

import { type ApiLogDispatcher, APPLICATION_NAME } from '../apilog/dispatcher.js';
import { exceptionColumns } from '../apilog/exception.js';
import { accessRequestParams, errorRequestParams, ParamMap } from '../apilog/params.js';
import { familySanitizeKeys, lookupRoute, operateTypeOf, type RouteMeta } from '../apilog/routes.js';
import { getLogger } from '../config/logger.js';
import { UserType } from '../common/enums/user-type.js';
import { allParameters } from './binding/params.js';
import { type RequestState, tryRequestState } from './request-state.js';
import { clientIp } from './web-context.js';

const logger = getLogger('apilog');

export interface ApiLogOptions {
  /** 异步写入；null 时两种日志都不记。 */
  readonly dispatcher: ApiLogDispatcher | null;
  /** yudao.access-log.enable（YUDAO_ACCESS_LOG_ENABLE，缺省开启）；错误日志没有开关。 */
  readonly accessLogEnable: boolean;
}

/** 一次请求里访问日志与错误日志用到的请求属性（Java 的 request attribute）。 */
interface ApiLogState {
  readonly dispatcher: ApiLogDispatcher;
  readonly begin: Date;
  /** 已匹配到处理器（ApiAccessLogInterceptor#preHandle），过滤器阶段失败时为 false。 */
  handled: boolean;
  /** 匹配到的处理器的元数据（表里没有时按没有注解处理）。 */
  route: RouteMeta | null;
  /** 统一响应写出的 CommonResult（GlobalResponseBodyHandler 设置的 common_result）。 */
  result: { code: number; msg: string } | null;
}

const states = new WeakMap<Request, ApiLogState>();

/** ApiRequestFilter 只处理 /admin-api、/app-api 前缀的请求。 */
function isApiPath(path: string): boolean {
  return path.startsWith('/admin-api') || path.startsWith('/app-api');
}

/** 全局中间件，放在 CORS 之后、读取请求体与认证之前。 */
export function apiLogMiddleware(options: ApiLogOptions): RequestHandler {
  return (request: Request, response: Response, next: NextFunction) => {
    const dispatcher = options.dispatcher;
    if (dispatcher === null) {
      next();
      return;
    }
    const state: ApiLogState = { dispatcher, begin: new Date(), handled: false, route: null, result: null };
    states.set(request, state);
    if (options.accessLogEnable && isApiPath(request.path)) {
      watchCompletion(request, response, () => {
        try {
          submitAccessLog(request, state);
        } catch (error) {
          logger.error({ path: request.path, err: error }, '组装 API 访问日志失败');
        }
      });
    }
    next();
  };
}

/**
 * 请求处理结束时调用一次 done（Java 在过滤器链返回后写访问日志，记的是处理器的真实结果，与客户端是否已断开无关）：
 *   - 正常结束：响应写完后的 'finish'；
 *   - 客户端提前断开：'close' 先到，这时处理器可能还在执行，等它调用 `response.end`（写出结果或错误）之后再记。
 * 处理器始终不调用 `end` 时不记：挂起的请求 Java 的过滤器链同样不返回；流式响应断开后走 `destroy` 不调用 `end` 时 Java 会记，
 * 当前没有流式路由（见 AGENTS.md）。
 */
function watchCompletion(request: Request, response: Response, done: () => void): void {
  let ended = false;
  let closed = false;
  let fired = false;
  const fire = (): void => {
    if (!fired) {
      fired = true;
      done();
    }
  };
  const originalEnd = response.end.bind(response) as (...args: unknown[]) => Response;
  (response as unknown as { end: (...args: unknown[]) => Response }).end = (...args: unknown[]): Response => {
    ended = true;
    try {
      return originalEnd(...args);
    } finally {
      if (closed) {
        fire();
      }
    }
  };
  response.once('close', () => {
    closed = true;
    if (ended || response.writableFinished) {
      fire();
    } else {
      logger.debug({ path: request.path }, '客户端在响应前断开，访问日志等处理结束后再记');
    }
  });
  // keep-alive 响应不会在每个请求完成时触发 close。文件下载直接调用 response.end，必须以 finish
  // 作为正常请求结束信号，否则访问日志会丢失。
  response.once('finish', fire);
}

/** 匹配到处理器：pattern 为路由模式（含 /admin-api 前缀）。 */
export function markHandler(request: Request, pattern: string): void {
  const state = states.get(request);
  if (state === undefined) {
    return;
  }
  state.handled = true;
  // 每条已登记的路由都应在表里（src/app-routes.spec.ts 检查）；万一没有，按没有注解处理，有意多删的键仍按路径取
  state.route = lookupRoute(request.method, pattern) ?? {
    module: '',
    name: '',
    operateType: -1,
    sanitizeKeys: familySanitizeKeys(request.path),
  };
}

/** 没有匹配到路由（404、405）但已进入 Spring MVC：结果码照记，没有处理器信息。 */
export function markDispatched(request: Request): void {
  const state = states.get(request);
  if (state !== undefined) {
    state.handled = true;
  }
}

/** 统一响应写出 CommonResult 时记下结果码；过滤器阶段直接写出的错误不记。 */
export function recordResult(request: Request, value: unknown): void {
  const state = states.get(request);
  if (state === undefined || !state.handled || typeof value !== 'object' || value === null) {
    return;
  }
  const { code, msg } = value as { code?: unknown; msg?: unknown };
  if (typeof code === 'number' && typeof msg === 'string') {
    state.result = { code, msg };
  }
}

/** HttpServletRequest#getRequestURI：请求行里的路径，不含查询串、不解码。 */
function requestUri(request: Request): string {
  const url = request.originalUrl;
  const index = url.indexOf('?');
  return index >= 0 ? url.slice(0, index) : url;
}

function userAgent(request: Request): string {
  return request.headers['user-agent'] ?? '';
}

/** WebFrameworkUtils#getLoginUserId、getLoginUserType：匿名时用户编号为 0，类型按路径前缀（其它路径为 0）。 */
function userIdAndType(request: Request, requestState: RequestState | null): { userId: bigint; userType: number } {
  const user = requestState?.loginUser ?? null;
  if (user !== null) {
    return { userId: user.id, userType: user.userType };
  }
  const path = request.path;
  const userType = path.startsWith('/admin-api') ? UserType.ADMIN : path.startsWith('/app-api') ? UserType.MEMBER : 0;
  return { userId: 0n, userType };
}

/** hutool getParamMap：Servlet 参数表（查询串与 POST 表单体参数）。 */
function paramMapOf(request: Request): ParamMap {
  return new ParamMap(allParameters(request));
}

/** CacheRequestBodyFilter 缓存的 JSON 请求体（Content-Type 以 application/json 开头，不区分大小写）；超出上限时没有。 */
function jsonBody(request: Request, requestState: RequestState | null): Buffer | null {
  const contentType = request.headers['content-type'] ?? '';
  if (!contentType.toLowerCase().startsWith('application/json')) {
    return null;
  }
  const body = requestState?.body ?? null;
  return body === null || body.overflow ? null : body.bytes;
}

/**
 * 日志请求参数在默认敏感键之外再删的键：匹配到处理器后用其 @ApiAccessLog(sanitizeKeys)（已合入有意多删的键）；过滤器阶段
 * 结束或没有匹配到路由时只按请求路径取有意多删的键。
 */
function sanitizeKeys(request: Request, state: ApiLogState): readonly string[] {
  if (state.route !== null) {
    return state.route.sanitizeKeys ?? [];
  }
  return familySanitizeKeys(request.path);
}

/** 日志的租户：请求的租户编号（与路由是否忽略租户无关），没有时为 0。 */
function tenantOf(tenantId: bigint | null | undefined): bigint {
  return tenantId ?? 0n;
}

function submitAccessLog(request: Request, state: ApiLogState): void {
  const route = state.route;
  if (route?.disabled === true) {
    return;
  }
  const requestState = tryRequestState(request);
  const end = new Date();
  const { userId, userType } = userIdAndType(request, requestState);
  const user = requestState?.loginUser ?? null;
  // TenantVisitContextInterceptor#afterCompletion 先换回用户自己的租户，访问日志在其后写入
  const tenantId = user !== null && user.visitTenantId !== null ? user.tenantId : requestState?.tenantId;
  state.dispatcher.submitAccess({
    traceId: '',
    userId,
    userType,
    applicationName: APPLICATION_NAME,
    requestMethod: request.method,
    requestUrl: requestUri(request),
    requestParams:
      route?.requestDisabled === true
        ? null
        : accessRequestParams(paramMapOf(request), jsonBody(request, requestState), sanitizeKeys(request, state)),
    userIp: clientIp(request),
    userAgent: userAgent(request),
    operateModule: route === null || route.module === '' ? null : route.module,
    operateName: route === null || route.name === '' ? null : route.name,
    operateType: route === null ? null : operateTypeOf(route, request.method),
    beginTime: state.begin,
    endTime: end,
    duration: end.getTime() - state.begin.getTime(),
    resultCode: state.result?.code ?? 0,
    resultMsg: state.result?.msg ?? '',
    tenantId: tenantOf(tenantId),
  });
}

/** GlobalExceptionHandler#createExceptionLog：系统异常时写错误日志，租户取当时的租户（切换租户后是访问的租户）。 */
export function submitErrorLog(request: Request, error: unknown): void {
  const state = states.get(request);
  if (state === undefined) {
    return;
  }
  try {
    const requestState = tryRequestState(request);
    const { userId, userType } = userIdAndType(request, requestState);
    const exception = exceptionColumns(error);
    state.dispatcher.submitError({
      traceId: '',
      userId,
      userType,
      applicationName: APPLICATION_NAME,
      requestMethod: request.method,
      requestUrl: requestUri(request),
      requestParams: errorRequestParams(paramMapOf(request), jsonBody(request, requestState), sanitizeKeys(request, state)),
      userIp: clientIp(request),
      userAgent: userAgent(request),
      exceptionTime: new Date(),
      exceptionName: exception.name,
      exceptionMessage: exception.message,
      exceptionRootCauseMessage: exception.rootCauseMessage,
      exceptionStackTrace: exception.stackTrace,
      exceptionClassName: exception.className,
      exceptionFileName: exception.fileName,
      exceptionMethodName: exception.methodName,
      exceptionLineNumber: exception.lineNumber,
      operator: requestState?.loginUser?.id ?? null,
      tenantId: tenantOf(requestState?.tenantId),
    });
  } catch (failure) {
    logger.error({ path: request.path, err: failure }, '组装 API 错误日志失败');
  }
}
