/**
 * 路由守卫，按 Java 的处理顺序：Spring Security 登录要求（401）→ TenantSecurityWebFilter（越权 403、未传租户 400、
 * 租户无效按业务错误）→ TenantVisitContextInterceptor（切换租户）→ @PreAuthorize（403，推迟到参数绑定之后）。
 */
import {
  type CanActivate,
  type ExecutionContext,
  Inject,
  Injectable,
  type NestInterceptor,
  type CallHandler,
} from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import type { Request, Response } from 'express';
import { catchError, mergeMap, type Observable } from 'rxjs';

import { exception, exception0, GlobalErrorCodes, ServiceException, SystemError } from '../common/exception/service-exception.js';
import { DataPermissionScope } from '../datapermission/data-permission.js';
import { getLogger } from '../config/logger.js';
import { isVisiting, VISIT_TENANT_ID_HEADER, VISIT_TENANT_PERMISSION } from '../security/login-user.js';
import { UserType } from '../common/enums/user-type.js';
import { TenantScope } from '../tenant/tenant-scope.js';
import { markDispatched, markHandler } from './api-log.js';
import { headerLong } from './http-middleware.js';
import { multipartFailure } from './binding/multipart.js';
import { type RequestState, requestState } from './request-state.js';
import { writeError } from './respond.js';
import { ACCESS_METADATA, type Access, isPathPermitAll, isTenantIgnorePath, routeMethodsFor } from './route.js';

const logger = getLogger('security');

const tenantForbidden = () => exception0(GlobalErrorCodes.FORBIDDEN.code, '您无权访问该租户的数据');
const tenantMissing = () => exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求的租户标识未传递，请进行排查');
const visitForbidden = () => exception0(GlobalErrorCodes.FORBIDDEN.code, '您无权切换租户');

/** yudao.tenant.ignore-visit-urls：`/admin-api/system/user/profile/**`、`/admin-api/system/auth/**`（含前缀本身）。 */
const IGNORE_VISIT_PREFIXES = ['/admin-api/system/user/profile', '/admin-api/system/auth'];

function isIgnoreVisitPath(path: string): boolean {
  return IGNORE_VISIT_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
}

/** 匹配到的路由模式（Express 设置的 request.route.path），取不到时用请求路径。 */
function routePattern(request: Request): string {
  const path = (request.route as { path?: unknown } | undefined)?.path;
  return typeof path === 'string' ? path : request.path;
}

/** ApiRequestFilter 只处理 /admin-api、/app-api 前缀的请求。 */
function isApiPath(path: string): boolean {
  return path.startsWith('/admin-api') || path.startsWith('/app-api');
}

/**
 * TenantSecurityWebFilter#doFilterInternal：已登录时请求租户与用户租户不一致返回 403，未传租户时取用户的租户；
 * 非忽略租户的 URL 要求有租户并校验租户合法（禁用、过期按业务错误）；忽略租户的 URL 不校验。
 */
async function checkTenant(request: Request, state: RequestState, ignore: boolean): Promise<void> {
  const user = state.loginUser;
  if (user !== null) {
    if (state.tenantId === null) {
      state.tenantId = user.tenantId;
    } else if (state.tenantId !== user.tenantId) {
      logger.error(
        { userTenant: String(user.tenantId), userId: String(user.id), tenantId: String(state.tenantId), path: request.path },
        '越权访问租户',
      );
      throw tenantForbidden();
    }
  }
  if (ignore) {
    state.tenantIgnore = true;
    return;
  }
  if (state.tenantId === null) {
    logger.error({ path: request.path }, '未传递租户编号');
    throw tenantMissing();
  }
  await state.backend.validTenant(state.tenantId);
}

/**
 * TenantVisitContextInterceptor#preHandle：visit-tenant-id 与当前租户不同、路径不在排除列表时，要求
 * system:tenant:visit 权限，之后切换到目标租户并跳过功能权限判定。与 Java 一致，不校验目标租户是否存在、启用或过期。
 */
async function visitTenant(request: Request, state: RequestState): Promise<void> {
  const user = state.loginUser;
  const visit = headerLong(request, VISIT_TENANT_ID_HEADER);
  if (user === null || visit === null || (state.tenantId !== null && visit === state.tenantId)) {
    return;
  }
  if (isIgnoreVisitPath(request.path)) {
    return;
  }
  if (state.tenantId === null) {
    throw new Error('切换租户时 TenantContextHolder 不存在租户编号');
  }
  if (!(await state.backend.hasAnyPermissions(user, state.tenantId, [VISIT_TENANT_PERMISSION]))) {
    throw visitForbidden();
  }
  state.loginUser = { ...user, visitTenantId: visit };
  state.tenantId = visit;
}

@Injectable()
export class SecurityGuard implements CanActivate {
  constructor(@Inject(Reflector) private readonly reflector: Reflector) {}

  async canActivate(context: ExecutionContext): Promise<boolean> {
    const access = this.reflector.get<Access | undefined>(ACCESS_METADATA, context.getHandler());
    if (access === undefined) {
      throw new Error(`路由没有用 @Route 登记访问规则：${context.getClass().name}#${context.getHandler().name}`);
    }
    const request = context.switchToHttp().getRequest<Request>();
    const state = requestState(request);
    // @PermitAll 只按登记的方法放行：GET 隐式接受的 HEAD 仍要求登录，按路径放行的路由除外
    const permitted = request.method === 'HEAD' ? access.pathPermitAll === true : access.permitAll === true;
    if (!permitted && state.loginUser === null) {
      throw exception(GlobalErrorCodes.UNAUTHORIZED);
    }
    // TenantSecurityWebFilter 是 ApiRequestFilter，不处理 /admin-api、/app-api 之外的路径（如 /infra/sse/connect）
    if (isApiPath(request.path)) {
      await checkTenant(request, state, access.tenantIgnore === true);
    }
    checkMultipart(request);
    // 过滤器链走完、进入 Spring MVC（ApiAccessLogInterceptor 记下处理器）：之后的结果码与处理器信息记进访问日志
    markHandler(request, routePattern(request));
    await visitTenant(request, state);
    const user = state.loginUser;
    if (access.permissions && access.permissions.length > 0 && !(user !== null && isVisiting(user))) {
      // @PreAuthorize 是控制器方法上的拦截器，Spring MVC 先解析并校验参数（400）再调用方法，所以权限码推迟到
      // 参数绑定之后、访问数据之前判定（authorize；tenantScope 会先调用它）
      state.pendingPermissions = access.permissions;
    }
    return true;
  }
}

/**
 * 判定路由登记的权限码（@PreAuthorize），参数绑定完后调用；判定通过后才清掉待判定的权限码，同一请求通过后不再判定。
 * 没有权限时抛 403，待判定的权限码保留（处理函数即使吞掉这次 403，兜底拦截器仍会补判）。
 */
export async function authorize(request: Request): Promise<void> {
  const state = requestState(request);
  const permissions = state.pendingPermissions;
  if (permissions === null) {
    return;
  }
  const user = state.loginUser;
  if (user === null || state.tenantId === null) {
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
  if (!(await state.backend.hasAnyPermissions(user, state.tenantId, permissions))) {
    logger.warn({ userId: String(user.id), path: request.path }, '没有该操作权限');
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
  state.pendingPermissions = null;
}

/** 当前请求的租户作用域：先判定权限码；@TenantIgnore 的路由为忽略租户；需要租户却没有时返回 400。 */
export async function tenantScope(request: Request): Promise<TenantScope> {
  await authorize(request);
  const state = requestState(request);
  if (state.tenantIgnore) {
    return TenantScope.ignore('@TenantIgnore 接口');
  }
  if (state.tenantId === null) {
    throw tenantMissing();
  }
  return TenantScope.of(state.tenantId);
}

const dataScopes = new WeakMap<Request, DataPermissionScope>();

/**
 * 当前请求的部门数据权限（DeptDataPermissionRule#getExpression）：先判定权限码；未登录、非管理员时规则不生效；
 * 正在访问其它租户时跳过（skipPermissionCheck）；其余按当前租户查询登录用户的数据权限，同一请求只查一次
 * （Java 缓存在 LoginUser 的 context）。
 */
export async function dataScope(request: Request): Promise<DataPermissionScope> {
  await authorize(request);
  const cached = dataScopes.get(request);
  if (cached !== undefined) {
    return cached;
  }
  const state = requestState(request);
  const user = state.loginUser;
  let scope: DataPermissionScope;
  if (user === null) {
    scope = DataPermissionScope.ignore('未登录，数据权限规则不生效');
  } else if (user.userType !== UserType.ADMIN) {
    scope = DataPermissionScope.ignore('非管理员，数据权限规则不生效');
  } else if (isVisiting(user)) {
    scope = DataPermissionScope.ignore('跨租户访问 skipPermissionCheck');
  } else if (state.tenantId === null) {
    // DeptDataPermissionRule 按租户取数据权限时对空的租户编号拆箱失败；不能当成不过滤
    throw new SystemError('已登录但没有租户上下文，无法取得部门数据权限');
  } else {
    scope = DataPermissionScope.of(user.id, await state.backend.getDeptDataPermission(state.tenantId, user.id));
  }
  dataScopes.set(request, scope);
  return scope;
}

/** 兜底拦截器遇到这些异常时不补判：参数错误先于权限判定，403 是 authorize 本身的结论。 */
const SKIP_RECHECK_CODES: ReadonlySet<number> = new Set([GlobalErrorCodes.BAD_REQUEST.code, GlobalErrorCodes.FORBIDDEN.code]);

/**
 * 处理函数结束时权限码仍未判定（漏调 authorize、tenantScope、dataScope）：按缺陷记 ERROR 日志并补判。
 *
 * 只防结果泄露，不防写入：补判发生在处理函数执行之后，已做的写操作不会回退，所以处理函数必须在访问数据前自行判定；
 * E2E 入口（e2e/nodejs/run.sh）把服务日志里的这条 ERROR 当作失败。
 *   - 正常返回：写出结果前补判，没有权限时 403、不写出结果。
 *   - 抛出业务异常（非参数错误的 ServiceException）：Java 的业务异常只会在 @PreAuthorize 之后出现，先补判，没有权限时
 *     改为 403，不向无权限的用户暴露业务结果（如是否存在）。参数错误（400）与系统异常照原样抛出（参数绑定先于权限判定）。
 *   - 处理函数已自行写出响应（`@Res()`、流式）：无法再改写状态码，只记 ERROR。这类处理函数必须在写出前判定。
 */
@Injectable()
export class PendingPermissionInterceptor implements NestInterceptor {
  intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> {
    const http = context.switchToHttp();
    const request = http.getRequest<Request>();
    const response = http.getResponse<Response>();
    const check = async (): Promise<void> => {
      const pending = requestState(request).pendingPermissions;
      if (pending === null) {
        return;
      }
      logger.error({ path: request.path, permissions: pending }, '处理函数没有判定权限码');
      if (!response.headersSent) {
        await authorize(request);
      }
    };
    return next.handle().pipe(
      mergeMap(async (value: unknown) => {
        await check();
        return value;
      }),
      catchError(async (error: unknown) => {
        // 403 是 authorize 本身的结论（失败时待判定的权限码保留），不是漏判
        if (error instanceof ServiceException && !SKIP_RECHECK_CODES.has(error.code)) {
          await check();
        }
        throw error;
      }),
    );
  }
}

/**
 * DispatcherServlet#checkMultipart：multipart/form-data 解析失败时，在查找处理器（405、404）、切换租户校验与处理器之前
 * 报错（过滤器阶段的 401、租户守卫照常在前）；结果码记进访问日志，没有处理器信息。
 */
function checkMultipart(request: Request): void {
  const failure = multipartFailure(request);
  if (failure !== null) {
    markDispatched(request);
    throw failure;
  }
}

/**
 * 未匹配的路由与方法不匹配（Go NoRoute、NoMethod 同一套顺序）：未登录 401（按路径放行的路由除外）；之后 API 路径先过
 * TenantSecurityWebFilter（是否忽略租户按路径判断）；路径存在但方法不对时 405（Java 在查找处理器时抛出，不经过
 * 切换租户的拦截器）；否则过切换租户的校验后 404。
 */
export async function handleUnmatchedRoute(request: Request, response: Response): Promise<void> {
  try {
    const state = requestState(request);
    // 按路径放行（不限方法）的路由：匿名请求同样不要求登录，走到查找处理器才报 405、404
    if (state.loginUser === null && !isPathPermitAll(request.path)) {
      throw exception(GlobalErrorCodes.UNAUTHORIZED);
    }
    if (isApiPath(request.path)) {
      await checkTenant(request, state, isTenantIgnorePath(request.path));
    }
    checkMultipart(request);
    // 进入 Spring MVC 后查找处理器失败（405、404）：结果码照记，没有处理器信息
    markDispatched(request);
    const methods = routeMethodsFor(request.path);
    if (methods.length > 0) {
      throw exception0(
        GlobalErrorCodes.METHOD_NOT_ALLOWED.code,
        `请求方法不正确:Request method '${request.method}' is not supported`,
      );
    }
    await visitTenant(request, state);
    throw exception0(GlobalErrorCodes.NOT_FOUND.code, `请求地址不存在:${request.path.replace(/^\/|\/$/g, '')}`);
  } catch (error) {
    writeError(request, response, error);
  }
}
