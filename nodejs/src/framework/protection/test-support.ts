/**
 * 限流、幂等单测共用的假执行上下文，只给 *.spec.ts 用。
 */
import type { CallHandler, ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';
import { defer, firstValueFrom, type Observable } from 'rxjs';

import type { LoginUser } from '../security/login-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { initRequestState } from '../web/request-state.js';

export interface FakeRequestInit {
  readonly params?: Record<string, string>;
  readonly query?: Record<string, unknown>;
  readonly body?: string;
  readonly contentType?: string;
  readonly ip?: string;
  readonly user?: { readonly id: bigint; readonly userType: number } | null;
}

export function fakeContext(target: new () => object, method: string, init: FakeRequestInit = {}): ExecutionContext {
  const request = {
    headers: init.contentType === undefined ? {} : { 'content-type': init.contentType },
    params: init.params ?? {},
    query: init.query ?? {},
    socket: { remoteAddress: init.ip ?? '10.0.0.1' },
  } as unknown as Request;
  initRequestState(request, {
    tenantId: 1n,
    tenantIgnore: false,
    loginUser: (init.user ?? null) as LoginUser | null,
    backend: {} as SecurityBackend,
    pendingPermissions: null,
    body: init.body === undefined ? null : { bytes: Buffer.from(init.body, 'utf8'), overflow: false },
    formParams: null,
  });
  const handler = (target.prototype as Record<string, unknown>)[method] as () => unknown;
  return {
    getClass: () => target,
    getHandler: () => handler,
    switchToHttp: () => ({ getRequest: () => request }),
  } as unknown as ExecutionContext;
}

/** 跑一次拦截器：处理方法由 handle 提供，返回最终结果（或抛出的异常）。 */
export function run(
  interceptor: { intercept(context: ExecutionContext, next: CallHandler): Observable<unknown> },
  context: ExecutionContext,
  handle: () => Promise<unknown> | unknown = () => 'ok',
): Promise<unknown> {
  const next: CallHandler = { handle: () => defer(async () => handle()) };
  return firstValueFrom(interceptor.intercept(context, next));
}
