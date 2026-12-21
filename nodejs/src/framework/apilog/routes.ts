/**
 * 路由在访问日志里的元数据：Java 控制器类上的 @Tag(name)、方法上的 @Operation(summary) 与 @ApiAccessLog
 * （ApiAccessLogFilter#buildApiAccessLog）。表 routes.generated.ts 由 scripts/gen-apilog-routes.mjs 生成，这里负责查找、合入有意多删的键与推断操作分类。
 */
import { posix } from 'node:path';

import { OperateType } from './enums/operate-type.js';
import { JAVA_ROUTES } from './routes.generated.js';

export interface RouteMeta {
  /** operate_module：@Tag.name。 */
  readonly module: string;
  /** operate_name：@Operation.summary。 */
  readonly name: string;
  /** @ApiAccessLog(operateType) 的第一个值；-1 表示按 HTTP 方法推断（operateTypeOf）。 */
  readonly operateType: number;
  /** @ApiAccessLog(enable = false)：不记访问日志。 */
  readonly disabled?: boolean;
  /** @ApiAccessLog(requestEnable = false)：访问日志不记 request_params（错误日志照常记）。 */
  readonly requestDisabled?: boolean;
  /** @ApiAccessLog(sanitizeKeys)：在默认敏感键之外再删除的键（已合入 FAMILY_SANITIZE_KEYS）。 */
  readonly sanitizeKeys?: readonly string[];
}

/**
 * 在 Java 注解之外有意多删的键（与 Go 的 familySanitizeKeys 同一份清单）：能看 API 日志的权限与这些接口的权限相互独立，
 * Java 这些接口没有 @ApiAccessLog(sanitizeKeys)，会原样记下。
 *   - 参数配置的创建与修改不记 value：可能是不可见配置（visible=false）里的凭据；
 *   - 文件登记不记 url：前端直传后登记的地址可能带预签名查询串；
 *   - 社交登录、绑定不记授权码与 state，社交客户端与 OAuth2 客户端的写入不记密钥，批量删除令牌不记令牌；
 *   - 短信登录、找回密码不记短信验证码。
 * Node 尚未实现的接口也列在这里：没有匹配到路由（404、405）时按路径取，同样要删。
 */
const FAMILY_SANITIZE_KEYS: Readonly<Record<string, readonly string[]>> = {
  'POST /admin-api/infra/config/create': ['value'],
  'PUT /admin-api/infra/config/update': ['value'],
  'POST /admin-api/infra/file/create': ['url'],
  'POST /app-api/infra/file/create': ['url'],
  'POST /admin-api/system/auth/login': ['socialCode', 'socialState'],
  'POST /admin-api/system/auth/social-login': ['code', 'state'],
  'POST /admin-api/system/social-user/bind': ['code', 'state'],
  'POST /admin-api/system/social-client/create': ['clientSecret'],
  'PUT /admin-api/system/social-client/update': ['clientSecret'],
  'POST /admin-api/system/oauth2-client/create': ['secret'],
  'PUT /admin-api/system/oauth2-client/update': ['secret'],
  'DELETE /admin-api/system/oauth2-token/delete-list': ['accessTokens'],
  'POST /admin-api/system/auth/sms-login': ['code'],
  'POST /admin-api/system/auth/reset-password': ['code'],
};

/** FAMILY_SANITIZE_KEYS 展开成（路径, 键）并排序：未匹配路由时按路径查找，结果顺序固定。 */
const SORTED_FAMILY_RULES: ReadonlyArray<{ path: string; key: string }> = Object.entries(FAMILY_SANITIZE_KEYS)
  .flatMap(([route, keys]) => keys.map((key) => ({ path: route.slice(route.indexOf(' ') + 1), key })))
  .sort((a, b) => compare(`${a.path} ${a.key}`, `${b.path} ${b.key}`));

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * 路由表的键。HEAD 由 GET 映射处理（Spring 没有单独的 HEAD 映射），元数据按 GET 查；operate_type 仍按实际方法推断。
 * Express 的路由模式换成 Spring 的写法：`:参数` 为 `{参数}`，末尾的 `*参数` 为 `**`；末尾的 `{/}`（只为 `**` 匹配零段的
 * `/get`、`/get/` 另登记的路由）同样为 `/**`。
 */
function routeKey(method: string, pattern: string): string {
  const spring = pattern
    .replace(/\/:([A-Za-z0-9_]+)/g, '/{$1}')
    .replace(/\/\*[A-Za-z0-9_]*$/, '/**')
    .replace(/\{\/\}$/, '/**');
  return `${method === 'HEAD' ? 'GET' : method} ${spring}`;
}

/** 生成物的路由不在固定 Java 控制器表里，在装配生成的模块时登记。 */
const generatedRoutes = new Map<string, RouteMeta>();

export function registerRouteMeta(method: string, pattern: string, meta: RouteMeta): void {
  generatedRoutes.set(routeKey(method, pattern), meta);
}

/** 按 HTTP 方法与路由模式（含 /admin-api 前缀）查元数据，合入有意多删的键；表里没有时为 null。 */
export function lookupRoute(method: string, pattern: string): RouteMeta | null {
  const key = routeKey(method, pattern);
  const route = JAVA_ROUTES[key] ?? generatedRoutes.get(key);
  if (route === undefined) {
    return null;
  }
  const extra = FAMILY_SANITIZE_KEYS[key];
  if (extra === undefined || extra.length === 0) {
    return route;
  }
  return { ...route, sanitizeKeys: [...(route.sanitizeKeys ?? []), ...extra] };
}

/**
 * 过滤器阶段结束、还没有匹配处理器时日志按它多删参数（模块、操作名与 @ApiAccessLog 配置仍然不带）：
 * 按规整后的请求路径与规则里的路径逐个比较，不看方法，取所有同路径规则的键。
 */
export function familySanitizeKeys(requestPath: string): string[] {
  if (requestPath === '') {
    return [];
  }
  const path = posix.normalize(requestPath).replace(/(.)\/$/, '$1');
  const keys: string[] = [];
  for (const rule of SORTED_FAMILY_RULES) {
    if (rule.path === path && !keys.includes(rule.key)) {
      keys.push(rule.key);
    }
  }
  return keys;
}

/** ApiAccessLogFilter#parseOperateLogType：注解指定时取注解；否则 GET 查询、POST 新增、PUT 修改、DELETE 删除，其它为 OTHER。 */
export function operateTypeOf(route: RouteMeta, method: string): number {
  if (route.operateType >= 0) {
    return route.operateType;
  }
  switch (method) {
    case 'GET':
      return OperateType.GET;
    case 'POST':
      return OperateType.CREATE;
    case 'PUT':
      return OperateType.UPDATE;
    case 'DELETE':
      return OperateType.DELETE;
    default:
      return OperateType.OTHER;
  }
}

/** 已登记路由的元数据是否都在表里（单元测试用）。 */
export function hasRouteMeta(method: string, pattern: string): boolean {
  return lookupRoute(method, pattern) !== null;
}
