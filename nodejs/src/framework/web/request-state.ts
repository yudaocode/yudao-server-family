/**
 * 每个请求在 framework/web 里携带的状态。Express 的请求对象只出现在 controller 与 framework/web。
 */
import type { Request } from 'express';

import type { LoginUser } from '../security/login-user.js';
import type { SecurityBackend } from '../security/security-backend.js';
import type { MultipartForm } from './binding/multipart.js';

/** 请求体：只读一次，原样保留字节，按需解码（JSON 在绑定时解析，表单体在取参数时解析）。 */
export interface RawBody {
  readonly bytes: Buffer;
  /** 读取被放弃（超过上限）。 */
  readonly overflow: boolean;
}

export interface RequestState {
  /** TenantContextHolder：当前租户（tenant-id 请求头，登录后可能取自令牌）。 */
  tenantId: bigint | null;
  /** 当前路由是否忽略租户（@TenantIgnore）。 */
  tenantIgnore: boolean;
  loginUser: LoginUser | null;
  backend: SecurityBackend;
  /** 守卫登记、等参数绑定完再判定的权限码（@PreAuthorize）。判定后置为 null。 */
  pendingPermissions: readonly string[] | null;
  body: RawBody | null;
  /** application/x-www-form-urlencoded 表单体解析出的参数（POST），按出现顺序。 */
  formParams: Array<[string, string]> | null;
  /** multipart/form-data 的解析结果；不是 multipart 时为 null，尚未解析时为 undefined。 */
  multipart?: MultipartForm | null;
}

const STATE = Symbol('yudaoRequestState');

type StatefulRequest = Request & { [STATE]?: RequestState };

export function initRequestState(request: Request, state: RequestState): RequestState {
  (request as StatefulRequest)[STATE] = state;
  return state;
}

/** 当前请求的状态；认证中间件还没有执行（请求在它之前结束）时为 null。 */
export function tryRequestState(request: Request): RequestState | null {
  return (request as StatefulRequest)[STATE] ?? null;
}

/** 当前请求的状态；中间件没有执行（框架装配错误）时抛错。 */
export function requestState(request: Request): RequestState {
  const state = (request as StatefulRequest)[STATE];
  if (!state) {
    throw new Error('请求没有经过 framework/web 的认证中间件');
  }
  return state;
}
