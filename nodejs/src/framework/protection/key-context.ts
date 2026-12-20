/**
 * Key 解析器的输入：对应 Java 的 JoinPoint 加上 WebFrameworkUtils、ServletUtils 取到的请求信息。
 *
 * 解析器只依赖这个纯数据对象，不碰 Express，便于单测；由 {@link buildKeyContext} 从请求构造。
 */
import { createHash } from 'node:crypto';

import type { ExecutionContext } from '@nestjs/common';
import type { Request } from 'express';

import { tryRequestState } from '../web/request-state.js';
import { clientIp } from '../web/web-context.js';

export interface KeyContext {
  /** Java `joinPoint.getSignature().toString()` 的对应：`类名.方法名`。 */
  readonly signature: string;
  /** Java `joinPoint.getArgs()` 的对应：路径参数、查询参数、请求体（见 buildKeyContext）。 */
  readonly args: readonly unknown[];
  /** Expression 解析器可引用的变量（Java 为方法参数名）。 */
  readonly variables: Readonly<Record<string, unknown>>;
  /** WebFrameworkUtils.getLoginUserId()，未登录为 null。 */
  readonly loginUserId: bigint | null;
  /** WebFrameworkUtils.getLoginUserType()，未登录为 null。 */
  readonly loginUserType: number | null;
  /** ServletUtils.getClientIP()。 */
  readonly clientIp: string;
}

/** StrUtils#joinMethodArgs：参数用逗号连接，null 记为空串；Java 里 servlet、spring web 类型的参数记空串，这里不会有。 */
export function joinMethodArgs(args: readonly unknown[]): string {
  return args.map((item) => (item === null || item === undefined ? '' : stringifyArg(item))).join(',');
}

function stringifyArg(item: unknown): string {
  return typeof item === 'object' ? JSON.stringify(item) : String(item as string | number | bigint | boolean);
}

/** Hutool SecureUtil#md5：小写十六进制。 */
export function md5(text: string): string {
  return createHash('md5').update(text, 'utf8').digest('hex');
}

function requestBody(request: Request): { text: string; parsed: unknown } | null {
  const state = tryRequestState(request);
  const body = state?.body ?? null;
  if (body === null || body.overflow || body.bytes.length === 0) {
    return null;
  }
  const contentType = String(request.headers['content-type'] ?? '').toLowerCase();
  if (!contentType.includes('json') && !contentType.includes('x-www-form-urlencoded')) {
    return null;
  }
  const text = body.bytes.toString('utf8');
  let parsed: unknown = text;
  if (contentType.includes('json')) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }
  return { text, parsed };
}

/**
 * 从请求构造 KeyContext。
 *
 * NestJS 拦截器先于参数绑定，拿不到 Java 里已绑定的方法参数，所以 args 取请求里决定方法入参的几部分：
 *   1. 路径参数的值（按路由模式里的顺序）；2. 非空的查询参数（整体按 JSON 文本）；3. JSON、表单请求体的原文。
 * 这与 Java 的 toString 拼法不同（key 的 md5 与 Java 不同，但同一请求内容的 key 稳定），不必与 Java 互通。
 */
export function buildKeyContext(context: ExecutionContext): KeyContext {
  const request = context.switchToHttp().getRequest<Request>();
  const state = tryRequestState(request);
  const params = { ...(request.params as Record<string, string>) };
  const query = { ...(request.query as Record<string, unknown>) };
  const body = requestBody(request);
  const args: unknown[] = Object.values(params);
  if (Object.keys(query).length > 0) {
    args.push(query);
  }
  if (body !== null) {
    args.push(body.text);
  }
  return {
    signature: `${context.getClass().name}.${context.getHandler().name}`,
    args,
    variables: { ...query, ...params, params, query, body: body?.parsed ?? null },
    loginUserId: state?.loginUser?.id ?? null,
    loginUserType: state?.loginUser?.userType ?? null,
    clientIp: clientIp(request),
  };
}
