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
import { type Observable, tap } from 'rxjs';

import { exception, exception0, GlobalErrorCodes } from '../exception/service-exception.js';
import { getLogger } from '../log/logger.js';
import { isVisiting, VISIT_TENANT_ID_HEADER, VISIT_TENANT_PERMISSION } from '../security/login-user.js';
import { TenantScope } from '../tenant/tenant-scope.js';
import { headerLong } from './http-middleware.js';
import { type RequestState, requestState } from './request-state.js';
import { writeError } from './respond.js';
import { ACCESS_METADATA, type Access, isTenantIgnorePath, routeMethodsFor } from './route.js';

const logger = getLogger('security');

const tenantForbidden = () => exception0(GlobalErrorCodes.FORBIDDEN.code, '您无权访问该租户的数据');
const tenantMissing = () => exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求的租户标识未传递，请进行排查');
const visitForbidden = () => exception0(GlobalErrorCodes.FORBIDDEN.code, '您无权切换租户');

/** yudao.tenant.ignore-visit-urls：`/admin-api/system/user/profile/**`、`/admin-api/system/auth/**`（含前缀本身）。 */
const IGNORE_VISIT_PREFIXES = ['/admin-api/system/user/profile', '/admin-api/system/auth'];

function isIgnoreVisitPath(path: string): boolean {
  return IGNORE_VISIT_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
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
    await checkTenant(request, state, access.tenantIgnore === true);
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

/** 判定路由登记的权限码（@PreAuthorize），参数绑定完后调用；同一请求只判定一次。没有权限时抛 403。 */
export async function authorize(request: Request): Promise<void> {
  const state = requestState(request);
  const permissions = state.pendingPermissions;
  if (permissions === null) {
    return;
  }
  state.pendingPermissions = null;
  const user = state.loginUser;
  if (user === null || state.tenantId === null) {
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
  if (!(await state.backend.hasAnyPermissions(user, state.tenantId, permissions))) {
    logger.warn({ userId: String(user.id), path: request.path }, '没有该操作权限');
    throw exception(GlobalErrorCodes.FORBIDDEN);
  }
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

/** 处理函数结束时权限码仍未判定，按缺陷记 ERROR 日志。 */
@Injectable()
export class PendingPermissionInterceptor implements NestInterceptor {
  intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> {
    const request = context.switchToHttp().getRequest<Request>();
    return next.handle().pipe(
      tap(() => {
        const pending = requestState(request).pendingPermissions;
        if (pending !== null) {
          logger.error({ path: request.path, permissions: pending }, '处理函数没有判定权限码');
        }
      }),
    );
  }
}

/**
 * 未匹配的路由与方法不匹配（Go NoRoute、NoMethod 同一套顺序）：未登录 401；已登录时 API 路径先过
 * TenantSecurityWebFilter（是否忽略租户按路径判断）；路径存在但方法不对时 405（Java 在查找处理器时抛出，不经过
 * 切换租户的拦截器）；否则过切换租户的校验后 404。
 */
export async function handleUnmatchedRoute(request: Request, response: Response): Promise<void> {
  try {
    const state = requestState(request);
    if (state.loginUser === null) {
      throw exception(GlobalErrorCodes.UNAUTHORIZED);
    }
    if (isApiPath(request.path)) {
      await checkTenant(request, state, isTenantIgnorePath(request.path));
    }
    const methods = routeMethodsFor(request.path);
    if (methods.length > 0) {
      throw exception0(
        GlobalErrorCodes.METHOD_NOT_ALLOWED.code,
        `请求方法不正确:Request method '${request.method}' is not supported`,
      );
    }
    await visitTenant(request, state);
    throw exception0(GlobalErrorCodes.NOT_FOUND.code, `请求地址不存在:${request.path.replace(/^\//, '')}`);
  } catch (error) {
    writeError(request, response, error);
  }
}
