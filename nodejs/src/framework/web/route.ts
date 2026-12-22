/**
 * 路由登记：每条路由用 `@Route` 一次写清方法、路径与访问规则（免登录、忽略租户、Java 权限码）。
 *
 * - 路径默认挂在 `/admin-api` 下；POST 等写方法也返回 HTTP 200（Nest 默认 201，Java 是 200）。
 * - GET 路由由 Express 同时接受 HEAD（Spring 的 GET 映射同样接受 HEAD）；@PermitAll 只按登记的方法放行，
 *   所以免登录的 GET 收到匿名 HEAD 仍要求登录，只有 `pathPermitAll` 的路由例外（守卫处理）。
 * - 登记的路由另存一份，供未匹配路由区分 404 与 405、按路径判断是否忽略租户（Java TenantSecurityWebFilter 的
 *   ignoreUrls 按 @TenantIgnore 方法的路径收集，不分 HTTP 方法）。
 */
import { applyDecorators, HttpCode, RequestMapping, RequestMethod, SetMetadata } from '@nestjs/common';
import { ApiBearerAuth, ApiExtension, ApiHeader, ApiOperation, ApiParam, ApiTags } from '@nestjs/swagger';

import { OperateType } from '../apilog/enums/operate-type.js';
import { lookupRoute } from '../apilog/routes.js';
import { ApiFile, ApiResult } from './openapi-response.js';
import { RESPONSE_DATA } from './openapi-responses.generated.js';

export interface Access {
  /** Java @PermitAll：免登录。 */
  readonly permitAll?: boolean;
  /** 模块 AuthorizeRequestsCustomizer 按路径放行（不限方法）：GET 隐式接受的 HEAD 也免登录。 */
  readonly pathPermitAll?: boolean;
  /** Java @TenantIgnore：不校验租户，数据访问忽略租户。 */
  readonly tenantIgnore?: boolean;
  /** Java @PreAuthorize("@ss.hasPermission(...)") / hasAnyPermissions 的权限码；空表示只要求登录。 */
  readonly permissions?: readonly string[];
}

/** 需要登录、校验租户（默认）。 */
export const AUTHENTICATED: Access = {};
/** 免登录，仍校验租户（如登录接口）。 */
export const PERMIT_ALL: Access = { permitAll: true };
/** 免登录且忽略租户。 */
export const PERMIT_ALL_TENANT_IGNORE: Access = { permitAll: true, tenantIgnore: true };

/** 需要登录并拥有任一权限码。 */
export function requirePermission(...permissions: string[]): Access {
  return { permissions };
}

export const ACCESS_METADATA = 'yudao:access';

export type HttpMethodName = 'GET' | 'POST' | 'PUT' | 'DELETE';

export interface RouteEntry {
  readonly method: HttpMethodName;
  readonly path: string;
  readonly access: Access;
}

const registry: RouteEntry[] = [];

/** 已登记的全部路由（只读）。 */
export function registeredRoutes(): readonly RouteEntry[] {
  return registry;
}

/**
 * 撤回按配置不登记的控制器的路由（如 yudao.sse.enable=false 时的 `/infra/sse/connect`）：@Route 在装饰时就已登记，
 * 控制器不进模块时要撤回，否则未匹配路由会按「方法不对」返回 405（Java 没有这个处理器，404）。
 */
export function withdrawRoutes(paths: readonly string[]): void {
  for (let i = registry.length - 1; i >= 0; i--) {
    if (paths.includes(registry[i]?.path ?? '')) {
      registry.splice(i, 1);
    }
  }
}

export interface RouteOptions {
  /** 路径不挂在 `/admin-api` 下（如 `/infra/ws`、`/infra/sse/connect`）。 */
  readonly api?: false;
}

export function Route(method: HttpMethodName, path: string, access: Access, options?: RouteOptions): MethodDecorator {
  const fullPath = options?.api === false ? path : `/admin-api${path}`;
  registry.push({ method, path: fullPath, access });
  const meta = lookupRoute(method, fullPath);
  const docs: MethodDecorator[] = [];
  if (meta !== null) {
    docs.push(ApiTags(meta.module), ApiOperation({ summary: meta.name }));
  }
  if (!access.permitAll) {
    docs.push(ApiBearerAuth('bearerAuth'));
  }
  if (access.permissions) {
    docs.push(ApiExtension('x-permissions', access.permissions));
  }
  const api = fullPath.startsWith('/admin-api/') || fullPath.startsWith('/app-api/');
  if (api) {
    // 默认响应；代码生成物与非 CommonResult 的响应由写在 @Route 上方的注解覆盖
    docs.push(meta?.operateType === OperateType.EXPORT ? ApiFile() : ApiResult(RESPONSE_DATA[`${method} ${fullPath}`]));
  }
  if (api && !access.tenantIgnore) {
    docs.push(ApiHeader({ name: 'tenant-id', required: access.permitAll === true, schema: { type: 'integer' } }));
  }
  for (const [, name] of fullPath.matchAll(/\/[:*](\w+)/g)) {
    docs.push(ApiParam({ name, type: name.endsWith('Id') ? 'integer' : 'string' }));
  }
  return applyDecorators(
    ...docs,
    RequestMapping({ path: fullPath, method: RequestMethod[method] }),
    HttpCode(200),
    SetMetadata(ACCESS_METADATA, access),
  );
}

/**
 * AntPathMatcher#match 在登记路由用到的写法上的语义：按 `/` 分段、忽略空段，字面段逐段相等，`:参数` 匹配一个非空段，
 * `*参数` 匹配其余部分；段都匹配时要求两者是否以 `/` 结尾一致。
 */
export function antMatch(pattern: string, path: string): boolean {
  if (pattern.startsWith('/') !== path.startsWith('/')) {
    return false;
  }
  const patternParts = pattern.split('/').filter((part) => part !== '');
  const pathParts = path.split('/').filter((part) => part !== '');
  for (let i = 0; i < patternParts.length; i++) {
    const part = patternParts[i] ?? '';
    if (part.startsWith('*')) {
      return true;
    }
    const actual = pathParts[i];
    if (actual === undefined || (!part.startsWith(':') && part !== actual)) {
      return false;
    }
  }
  return patternParts.length === pathParts.length && pattern.endsWith('/') === path.endsWith('/');
}

/** 路径是否属于某条 @TenantIgnore 路由（不分方法）。 */
export function isTenantIgnorePath(path: string): boolean {
  return registry.some((route) => route.access.tenantIgnore === true && antMatch(route.path, path));
}

/**
 * 路径是否属于按路径放行（不限方法）的路由：Java 模块的 AuthorizeRequestsCustomizer 按路径 permitAll，Spring Security
 * 对任何方法都不要求登录（如下载路径的匿名 POST 走到 MVC 才报 405）。
 */
export function isPathPermitAll(path: string): boolean {
  return registry.some((route) => route.access.pathPermitAll === true && antMatch(route.path, path));
}

/** 路径上登记了哪些方法：用于区分 404 与 405（main.ts 开启了严格、区分大小写的路由，与 Spring 6 一致）。 */
export function routeMethodsFor(path: string): HttpMethodName[] {
  return registry.filter((route) => expressMatch(route.path, path)).map((route) => route.method);
}

/**
 * Express 严格路由：分段逐个比较（区分大小写、不忽略尾随斜杠），`:参数` 匹配一个非空段；末段 `*参数` 匹配其余部分
 * （至少一个字符）；末尾的 `{/}` 是可有可无的尾随斜杠。
 */
function expressMatch(pattern: string, path: string): boolean {
  if (pattern.endsWith('{/}')) {
    const base = pattern.slice(0, -'{/}'.length);
    return expressMatch(base, path) || expressMatch(`${base}/`, path);
  }
  const patternParts = pattern.split('/');
  const pathParts = path.split('/');
  const last = patternParts.length - 1;
  if (patternParts[last]?.startsWith('*') === true) {
    return (
      pathParts.length > last &&
      pathParts.slice(last).join('/') !== '' &&
      patternParts.slice(0, last).every((part, i) => (part.startsWith(':') ? (pathParts[i] ?? '') !== '' : part === pathParts[i]))
    );
  }
  if (patternParts.length !== pathParts.length) {
    return false;
  }
  return patternParts.every((part, i) => {
    const actual = pathParts[i] ?? '';
    return part.startsWith(':') ? actual !== '' : part === actual;
  });
}
