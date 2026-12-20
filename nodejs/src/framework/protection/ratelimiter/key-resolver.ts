/**
 * 限流 Key 解析器，对应 Java ratelimiter/core/keyresolver：
 * 默认、用户、客户端 IP、服务节点、表达式。除表达式外都是 md5(签名 + 参数 [+ 维度])。
 */
import { networkInterfaces } from 'node:os';

import { evaluateKeyExpression } from '../expression.js';
import { joinMethodArgs, type KeyContext, md5 } from '../key-context.js';

/** 解析器只需要注解里的 keyArg。 */
export interface KeyArgOptions {
  readonly keyArg: string;
}

export interface RateLimiterKeyResolver {
  resolve(context: KeyContext, options: KeyArgOptions): string;
}

export type RateLimiterKeyResolverClass = new () => RateLimiterKeyResolver;

/** DefaultRateLimiterKeyResolver：全局级别，md5(方法签名 + 参数)。 */
export class DefaultRateLimiterKeyResolver implements RateLimiterKeyResolver {
  resolve(context: KeyContext): string {
    return md5(context.signature + joinMethodArgs(context.args));
  }
}

/** UserRateLimiterKeyResolver：用户级别，md5(方法签名 + 参数 + 用户编号 + 用户类型)，未登录时为 "null"（同 Java 字符串拼接）。 */
export class UserRateLimiterKeyResolver implements RateLimiterKeyResolver {
  resolve(context: KeyContext): string {
    return md5(`${context.signature}${joinMethodArgs(context.args)}${String(context.loginUserId)}${String(context.loginUserType)}`);
  }
}

/** ClientIpRateLimiterKeyResolver：IP 级别，md5(方法签名 + 参数 + 客户端 IP)。 */
export class ClientIpRateLimiterKeyResolver implements RateLimiterKeyResolver {
  resolve(context: KeyContext): string {
    return md5(context.signature + joinMethodArgs(context.args) + context.clientIp);
  }
}

/** Hutool SystemUtil.getHostInfo().getAddress()：本机第一个非回环 IPv4，没有时 127.0.0.1。 */
export function localHostAddress(): string {
  for (const addresses of Object.values(networkInterfaces())) {
    for (const address of addresses ?? []) {
      if (address.family === 'IPv4' && !address.internal) {
        return address.address;
      }
    }
  }
  return '127.0.0.1';
}

/** ServerNodeRateLimiterKeyResolver：服务节点级别，md5(方法签名 + 参数 + `地址@进程号`)。 */
export class ServerNodeRateLimiterKeyResolver implements RateLimiterKeyResolver {
  constructor(private readonly serverNode: () => string = () => `${localHostAddress()}@${process.pid}`) {}

  resolve(context: KeyContext): string {
    return md5(context.signature + joinMethodArgs(context.args) + this.serverNode());
  }
}

/**
 * ExpressionRateLimiterKeyResolver：按 keyArg 表达式求值，结果直接作 Key（不做 md5）。
 * 表达式是 SpEL 的受限子集（见 expression.ts），变量见 KeyContext.variables。
 */
export class ExpressionRateLimiterKeyResolver implements RateLimiterKeyResolver {
  resolve(context: KeyContext, options: KeyArgOptions): string {
    // Java 把 null 结果直接交给 String.format，得到 "null"
    return String(evaluateKeyExpression(options.keyArg, context.variables));
  }
}

/** 内置的五个解析器实例。 */
export function builtinRateLimiterKeyResolvers(): RateLimiterKeyResolver[] {
  return [
    new DefaultRateLimiterKeyResolver(),
    new UserRateLimiterKeyResolver(),
    new ClientIpRateLimiterKeyResolver(),
    new ServerNodeRateLimiterKeyResolver(),
    new ExpressionRateLimiterKeyResolver(),
  ];
}
