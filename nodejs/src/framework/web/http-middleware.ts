/**
 * 路由之前的 Express 中间件，顺序对应 Java 的过滤器链：CorsFilter → 读取请求体 → TenantContextWebFilter +
 * Spring Security（防火墙检查，再由 TokenAuthenticationFilter 解析令牌，令牌无效按匿名）。
 */
import type { NextFunction, Request, RequestHandler, Response } from 'express';

import { ServiceException } from '../common/exception/service-exception.js';
import { obtainAuthorization, TENANT_ID_HEADER, TOKEN_HEADER, TOKEN_PARAMETER } from '../security/login-user.js';
import { UserType } from '../common/enums/user-type.js';
import type { SecurityBackend } from '../security/security-backend.js';
import { FORM_MAX_POST_SIZE, parameter } from './binding/params.js';
import { rejectRequest } from './http-firewall.js';
import { initRequestState } from './request-state.js';
import { writeError } from './respond.js';

/** 全局请求体上限 32 MiB（与 Rust、Go 一致）。超出后不再保留内容，绑定时报「请求体过大」。 */
export const MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024;

/**
 * Java YudaoWebAutoConfiguration#corsFilterBean（Spring CorsFilter + DefaultCorsProcessor）：允许任意来源模式、
 * 任意请求头与方法，携带凭据，不设置 Max-Age。预检请求直接返回 200 空响应体，多个值用 `,` 连接。不是跨域的请求也带 Vary。
 */
export function corsMiddleware(): RequestHandler {
  return (request: Request, response: Response, next: NextFunction) => {
    response.append('Vary', 'Origin');
    response.append('Vary', 'Access-Control-Request-Method');
    response.append('Vary', 'Access-Control-Request-Headers');
    const origin = request.headers.origin;
    if (origin === undefined || isSameOrigin(request, origin)) {
      next();
      return;
    }
    const requestMethod = request.headers['access-control-request-method'];
    const preflight = request.method === 'OPTIONS' && typeof requestMethod === 'string' && requestMethod !== '';
    response.setHeader('Access-Control-Allow-Origin', origin);
    if (preflight) {
      response.setHeader('Access-Control-Allow-Methods', requestMethod);
      const requested = splitHeaderValues(request.headers['access-control-request-headers']);
      if (requested.length > 0) {
        response.setHeader('Access-Control-Allow-Headers', requested.join(','));
      }
    }
    response.setHeader('Access-Control-Allow-Credentials', 'true');
    if (preflight) {
      response.status(200).end();
      return;
    }
    next();
  };
}

function splitHeaderValues(value: string | string[] | undefined): string[] {
  const values = Array.isArray(value) ? value : value === undefined ? [] : [value];
  return values
    .flatMap((item) => item.split(','))
    .map((item) => item.trim())
    .filter((item) => item !== '');
}

/** Spring CorsUtils#isCorsRequest：Origin 与请求的协议、主机、端口一致时不是跨域请求。 */
function isSameOrigin(request: Request, origin: string): boolean {
  return origin.toLowerCase() === `${request.protocol}://${request.headers.host ?? ''}`.toLowerCase();
}

/**
 * 读取请求体原始字节（只读一次，超过上限后丢弃内容并标记）。没有请求体的请求不等待。
 *
 * Tomcat Request#parseParameters：POST 表单声明的 Content-Length 超过 maxPostSize 2 MiB 时不读正文（没有请求体参数），
 * 照常进入过滤器与处理器；剩余正文超过 maxSwallowSize 2 MiB，响应后关闭连接。这里同样不等正文，标记为超限。
 */
export function rawBodyMiddleware(): RequestHandler {
  return (request: Request, response: Response, next: NextFunction) => {
    const length = request.headers['content-length'];
    const chunked = request.headers['transfer-encoding'] !== undefined;
    if (!chunked && (length === undefined || length === '0')) {
      next();
      return;
    }
    if (!chunked && isOversizedFormPost(request, length)) {
      bodyHolder.set(request, { bytes: Buffer.alloc(0), overflow: true });
      response.setHeader('Connection', 'close');
      next();
      return;
    }
    const chunks: Buffer[] = [];
    let size = 0;
    let overflow = false;
    request.on('data', (chunk: Buffer) => {
      size += chunk.length;
      if (size > MAX_REQUEST_BODY_BYTES) {
        overflow = true;
        chunks.length = 0;
        return;
      }
      chunks.push(chunk);
    });
    request.on('end', () => {
      bodyHolder.set(request, { bytes: overflow ? Buffer.alloc(0) : Buffer.concat(chunks), overflow });
      next();
    });
    request.on('error', (error) => next(error));
  };
}

/** POST、`application/x-www-form-urlencoded`、声明的长度超过 Tomcat maxPostSize。 */
function isOversizedFormPost(request: Request, length: string | undefined): boolean {
  const contentType = (request.headers['content-type'] ?? '').split(';')[0]?.trim().toLowerCase();
  return (
    request.method === 'POST' &&
    contentType === 'application/x-www-form-urlencoded' &&
    length !== undefined &&
    /^\d+$/.test(length) &&
    Number(length) > FORM_MAX_POST_SIZE
  );
}

/** 请求体在认证中间件建立请求状态之前读出，先暂存。 */
const bodyHolder = new WeakMap<Request, { bytes: Buffer; overflow: boolean }>();

/** 请求头里的编号：非整数按未传处理（Java 取 tenant-id 时 NumberUtil 解析失败返回 null）。 */
export function headerLong(request: Request, name: string): bigint | null {
  const value = request.headers[name];
  if (typeof value !== 'string' || !/^[+-]?\d+$/.test(value)) {
    return null;
  }
  const parsed = BigInt(value);
  return parsed >= -9223372036854775808n && parsed <= 9223372036854775807n ? parsed : null;
}

/** WebFrameworkUtils#getLoginUserType 按路径前缀推断的用户类型；其它路径不推断。 */
function expectedUserType(path: string): number | null {
  if (path.startsWith('/admin-api')) {
    return UserType.ADMIN;
  }
  if (path.startsWith('/app-api')) {
    return UserType.MEMBER;
  }
  return null;
}

/** 访问令牌：Authorization 请求头优先，为空再取 token 参数（查询串、表单体）。 */
export function obtainRequestAuthorization(request: Request): string {
  const header = request.headers[TOKEN_HEADER];
  const headerValue = typeof header === 'string' ? header : '';
  return obtainAuthorization(headerValue, headerValue === '' ? (parameter(request, TOKEN_PARAMETER) ?? '') : '');
}

/**
 * TenantContextWebFilter + 防火墙检查 + TokenAuthenticationFilter：解析 tenant-id 请求头与访问令牌。令牌不存在或过期按匿名处理，
 * 受保护的接口由守卫返回 401；管理端路径只接受管理员令牌，类型不符时 403。
 */
export function authenticateMiddleware(backend: SecurityBackend): RequestHandler {
  const handle = async (request: Request, response: Response, next: NextFunction): Promise<void> => {
    const state = initRequestState(request, {
      tenantId: headerLong(request, TENANT_ID_HEADER),
      tenantIgnore: false,
      loginUser: null,
      backend,
      pendingPermissions: null,
      body: bodyHolder.get(request) ?? null,
      formParams: null,
    });
    bodyHolder.delete(request);
    if (rejectRequest(request, response)) {
      return;
    }
    const token = obtainRequestAuthorization(request);
    if (token !== '') {
      try {
        const user = await backend.checkAccessToken(token);
        const expected = expectedUserType(request.path);
        if (expected !== null && user.userType !== expected) {
          writeError(request, response, new ServiceException(403, '没有该操作权限'));
          return;
        }
        state.loginUser = { ...user, visitTenantId: null };
      } catch (error) {
        if (!(error instanceof ServiceException)) {
          writeError(request, response, error);
          return;
        }
        // 令牌不存在或过期：免登录接口照常访问
      }
    }
    next();
  };
  return (request: Request, response: Response, next: NextFunction) => {
    handle(request, response, next).catch(next);
  };
}
