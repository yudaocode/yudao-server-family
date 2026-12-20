/**
 * 幂等 Key 解析器，对应 Java idempotent/core/keyresolver：默认、用户、表达式（拼法与限流的同名解析器相同）。
 */
import { evaluateKeyExpression } from '../expression.js';
import { joinMethodArgs, type KeyContext, md5 } from '../key-context.js';

export interface IdempotentKeyArgOptions {
  readonly keyArg: string;
}

export interface IdempotentKeyResolver {
  resolve(context: KeyContext, options: IdempotentKeyArgOptions): string;
}

export type IdempotentKeyResolverClass = new () => IdempotentKeyResolver;

/** DefaultIdempotentKeyResolver：全局级别，md5(方法签名 + 参数)。 */
export class DefaultIdempotentKeyResolver implements IdempotentKeyResolver {
  resolve(context: KeyContext): string {
    return md5(context.signature + joinMethodArgs(context.args));
  }
}

/** UserIdempotentKeyResolver：用户级别，md5(方法签名 + 参数 + 用户编号 + 用户类型)，未登录时为 "null"。 */
export class UserIdempotentKeyResolver implements IdempotentKeyResolver {
  resolve(context: KeyContext): string {
    return md5(`${context.signature}${joinMethodArgs(context.args)}${String(context.loginUserId)}${String(context.loginUserType)}`);
  }
}

/** ExpressionIdempotentKeyResolver：按 keyArg 表达式求值，结果直接作 Key（受限表达式，见 expression.ts）。 */
export class ExpressionIdempotentKeyResolver implements IdempotentKeyResolver {
  resolve(context: KeyContext, options: IdempotentKeyArgOptions): string {
    return String(evaluateKeyExpression(options.keyArg, context.variables));
  }
}

export function builtinIdempotentKeyResolvers(): IdempotentKeyResolver[] {
  return [new DefaultIdempotentKeyResolver(), new UserIdempotentKeyResolver(), new ExpressionIdempotentKeyResolver()];
}
