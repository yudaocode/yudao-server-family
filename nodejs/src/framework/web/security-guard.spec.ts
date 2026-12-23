import type { CallHandler, ExecutionContext } from '@nestjs/common';
import type { Request, Response } from 'express';
import { defer, firstValueFrom, type Observable, of, throwError } from 'rxjs';
import { describe, expect, it, vi } from 'vitest';

import { exception0, GlobalErrorCodes, ServiceException, SystemError } from '../common/exception/service-exception.js';
import { UserType } from '../common/enums/user-type.js';
import type { LoginUser } from '../security/login-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { initRequestState, requestState } from './request-state.js';
import { authorize, dataScope, PendingPermissionInterceptor } from './security-guard.js';

interface Setup {
  request: Request;
  check: ReturnType<typeof vi.fn>;
  intercept(handle: () => Observable<unknown>, headersSent?: boolean): Promise<unknown>;
}

function setup(granted: boolean, pending: readonly string[] | null): Setup {
  const request = { path: '/admin-api/x' } as Request;
  const check = vi.fn(() => Promise.resolve(granted));
  const backend = { hasAnyPermissions: check } as unknown as SecurityBackend;
  initRequestState(request, {
    tenantId: 1n,
    tenantIgnore: false,
    loginUser: { id: 1n } as unknown as LoginUser,
    backend,
    pendingPermissions: pending,
    body: null,
    formParams: null,
  });
  return {
    request,
    check,
    intercept(handle, headersSent = false) {
      const response = { headersSent } as Response;
      const context = {
        switchToHttp: () => ({ getRequest: () => request, getResponse: () => response }),
      } as unknown as ExecutionContext;
      const next: CallHandler = { handle };
      return firstValueFrom(new PendingPermissionInterceptor().intercept(context, next));
    },
  };
}

const PERMISSION = ['infra:redis:get-monitor-info'];
const isCode = (code: number) => (error: unknown) => error instanceof ServiceException && error.code === code;

describe('authorize', () => {
  it('判定通过后才清掉待判定的权限码，没有权限时保留', async () => {
    const denied = setup(false, PERMISSION);
    await expect(authorize(denied.request)).rejects.toSatisfy(isCode(403));
    expect(requestState(denied.request).pendingPermissions).toEqual(PERMISSION);

    const granted = setup(true, PERMISSION);
    await authorize(granted.request);
    expect(requestState(granted.request).pendingPermissions).toBeNull();
    await authorize(granted.request);
    expect(granted.check).toHaveBeenCalledTimes(1);
  });
});

describe('dataScope', () => {
  const admin = { id: 1n, userType: UserType.ADMIN, visitTenantId: null } as unknown as LoginUser;

  it('管理员已登录但没有租户上下文：系统异常，不放开数据范围', async () => {
    const { request } = setup(true, null);
    Object.assign(requestState(request), { loginUser: admin, tenantId: null });
    await expect(dataScope(request)).rejects.toBeInstanceOf(SystemError);
  });

  it('未登录时规则不生效', async () => {
    const { request } = setup(true, null);
    Object.assign(requestState(request), { loginUser: null, tenantId: null });
    expect((await dataScope(request)).ignored).toBe(true);
  });
});

describe('PendingPermissionInterceptor', () => {
  it('处理函数没有判定权限码时写出结果前补判：无权限 403，不返回结果', async () => {
    await expect(setup(false, PERMISSION).intercept(() => of('结果'))).rejects.toSatisfy(isCode(403));
  });

  it('补判通过或已判定时原样返回', async () => {
    await expect(setup(true, PERMISSION).intercept(() => of('结果'))).resolves.toBe('结果');
    await expect(setup(false, null).intercept(() => of('结果'))).resolves.toBe('结果');
  });

  it('处理函数吞掉 403 后继续返回：仍补判为 403', async () => {
    const s = setup(false, PERMISSION);
    const handle = () =>
      defer(async () => {
        await authorize(s.request).catch(() => undefined);
        return '结果';
      });
    await expect(s.intercept(handle)).rejects.toSatisfy(isCode(403));
  });

  it('未判定就抛出业务异常：无权限时改为 403，有权限时原样抛出', async () => {
    const notFound = () => throwError(() => exception0(1_002_008_001, '当前通知公告不存在'));
    await expect(setup(false, PERMISSION).intercept(notFound)).rejects.toSatisfy(isCode(403));
    await expect(setup(true, PERMISSION).intercept(notFound)).rejects.toSatisfy(isCode(1_002_008_001));
  });

  it('参数错误、403、系统异常照原样抛出，不补判（参数绑定先于权限判定）', async () => {
    const badRequest = setup(false, PERMISSION);
    await expect(
      badRequest.intercept(() => throwError(() => exception0(GlobalErrorCodes.BAD_REQUEST.code, '请求参数不正确:x'))),
    ).rejects.toSatisfy(isCode(400));
    expect(badRequest.check).not.toHaveBeenCalled();

    const system = setup(false, PERMISSION);
    await expect(system.intercept(() => throwError(() => new SystemError('NumberFormatException: x')))).rejects.toBeInstanceOf(
      SystemError,
    );
    expect(system.check).not.toHaveBeenCalled();

    const forbidden = setup(false, PERMISSION);
    const handle = () => defer(() => authorize(forbidden.request));
    await expect(forbidden.intercept(handle)).rejects.toSatisfy(isCode(403));
    expect(forbidden.check).toHaveBeenCalledTimes(1);
  });

  it('处理函数已自行写出响应：无法改写状态码，只记日志、不再判定', async () => {
    const s = setup(false, PERMISSION);
    await expect(s.intercept(() => of(undefined), true)).resolves.toBeUndefined();
    expect(s.check).not.toHaveBeenCalled();
  });
});
