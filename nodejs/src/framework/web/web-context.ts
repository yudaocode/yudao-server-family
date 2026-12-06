/**
 * 控制器取请求信息的入口：`@Ctx() ctx: WebContext`。service 与 repository 不接触 Express 的请求对象，
 * 控制器从这里取租户作用域、登录用户、请求方信息与 @RequestParam。
 */
import { createParamDecorator, type ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';

import { exception, GlobalErrorCodes } from '../exception/service-exception.js';
import type { LoginUser } from '../security/login-user.js';
import type { TenantScope } from '../tenant/tenant-scope.js';
import { obtainRequestAuthorization } from './http-middleware.js';
import { optionalStringParam, requiredStringParam } from './params.js';
import { requestState } from './request-state.js';
import { authorize, tenantScope } from './security-guard.js';

/** 请求方信息（登录日志、审计字段）。operator 为请求带的有效令牌对应的用户，匿名为 null。 */
export interface ClientInfo {
  readonly ip: string;
  readonly userAgent: string;
  readonly operator: bigint | null;
}

const CLIENT_IP_HEADERS = [
  'x-forwarded-for',
  'x-real-ip',
  'proxy-client-ip',
  'wl-proxy-client-ip',
  'http_client_ip',
  'http_x_forwarded_for',
];

/** Hutool ServletUtil#getClientIP：依次读代理头，取第一个非 unknown 的地址，最后用连接地址。 */
export function clientIp(request: Request): string {
  for (const name of CLIENT_IP_HEADERS) {
    const value = request.headers[name];
    const text = Array.isArray(value) ? value.join(',') : value;
    if (!text) {
      continue;
    }
    for (const part of text.split(',')) {
      const candidate = part.trim();
      if (candidate !== '' && candidate.toLowerCase() !== 'unknown') {
        return candidate;
      }
    }
  }
  const remote = request.socket.remoteAddress ?? '';
  return remote.startsWith('::ffff:') ? remote.slice(7) : remote;
}

export class WebContext {
  constructor(private readonly request: Request) {}

  /** 当前登录用户；匿名为 null。 */
  get loginUser(): LoginUser | null {
    return requestState(this.request).loginUser;
  }

  /** 需要登录的接口取当前用户（守卫已保证存在）。 */
  requireLoginUser(): LoginUser {
    const user = this.loginUser;
    if (user === null) {
      throw exception(GlobalErrorCodes.UNAUTHORIZED);
    }
    return user;
  }

  /** 判定路由登记的权限码（参数绑定完之后）。 */
  authorize(): Promise<void> {
    return authorize(this.request);
  }

  /** 当前请求的租户作用域（先判定权限码）。 */
  tenantScope(): Promise<TenantScope> {
    return tenantScope(this.request);
  }

  client(): ClientInfo {
    const user = this.loginUser;
    const userAgent = this.request.headers['user-agent'];
    return { ip: clientIp(this.request), userAgent: userAgent ?? '', operator: user === null ? null : user.id };
  }

  /** 访问令牌（Authorization 请求头，为空再取 token 参数）。 */
  accessToken(): string {
    return obtainRequestAuthorization(this.request);
  }

  /** `@RequestParam("name") String name`。 */
  requiredString(name: string): string {
    return requiredStringParam(this.request, name);
  }

  /** `@RequestParam(required = false) String name`。 */
  optionalString(name: string): string | null {
    return optionalStringParam(this.request, name);
  }
}

export const Ctx = createParamDecorator(
  (_data: unknown, context: ExecutionContext) => new WebContext(context.switchToHttp().getRequest<Request>()),
);
