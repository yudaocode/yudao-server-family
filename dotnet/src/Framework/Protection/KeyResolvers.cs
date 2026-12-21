namespace Yudao.Framework.Protection;

/// <summary>
/// Key 解析器，限流与幂等共用，对应 Java RateLimiterKeyResolver、IdempotentKeyResolver。
/// 特性的 <c>KeyResolver</c> 写实现类型，按类型从 DI 取实例；没有注册时用 <c>ActivatorUtilities</c> 创建。
/// </summary>
public interface IKeyResolver
{
    /// <summary>解析出 Key，不含 Redis 前缀。</summary>
    string Resolve(KeyContext key, string keyArg);
}

/// <summary>
/// 自定义表达式的求值器，供 <see cref="ExpressionKeyResolver"/> 使用。
/// 与 Java 的差异：Java 用 SpEL 解析 keyArg（变量是方法形参名）；.NET 不内置表达式引擎（同 Go），
/// 由使用方注册一个求值器，收到调用信息与特性上的 keyArg，返回值直接作为 Key（不取 MD5，与 Java 一致）。
/// </summary>
public interface IKeyExpressionEvaluator
{
    string Evaluate(KeyContext key, string keyArg);
}

/// <summary>函数形式的 <see cref="IKeyExpressionEvaluator"/>。</summary>
public sealed class DelegateKeyExpressionEvaluator(Func<KeyContext, string, string> evaluate) : IKeyExpressionEvaluator
{
    public string Evaluate(KeyContext key, string keyArg) => evaluate(key, keyArg);
}

/// <summary>全局级别：MD5(方法 + 参数)。</summary>
public sealed class DefaultKeyResolver : IKeyResolver
{
    public string Resolve(KeyContext key, string keyArg) => ProtectionKeys.Md5(key.Method + key.ArgsText);
}

/// <summary>用户级别：MD5(方法 + 参数 + 用户编号 + 用户类型)，未登录时拼 <c>null</c>。</summary>
public sealed class UserKeyResolver : IKeyResolver
{
    public string Resolve(KeyContext key, string keyArg) => ProtectionKeys.Md5(key.Method + key.ArgsText + key.UserPart);
}

/// <summary>IP 级别：MD5(方法 + 参数 + 客户端 IP)，没有请求时拼 <c>null</c>。仅限流使用（Java 幂等没有该解析器）。</summary>
public sealed class ClientIpKeyResolver : IKeyResolver
{
    public string Resolve(KeyContext key, string keyArg) => ProtectionKeys.Md5(key.Method + key.ArgsText + key.ClientIpPart);
}

/// <summary>节点级别：MD5(方法 + 参数 + <c>主机地址@进程号</c>)。仅限流使用（Java 幂等没有该解析器）。</summary>
public sealed class ServerNodeKeyResolver(string? node = null) : IKeyResolver
{
    public string Resolve(KeyContext key, string keyArg) =>
        ProtectionKeys.Md5(key.Method + key.ArgsText + (string.IsNullOrEmpty(node) ? ProtectionKeys.CurrentNode : node));
}

/// <summary>自定义表达式级别：交给 <see cref="IKeyExpressionEvaluator"/> 求值，结果直接作为 Key（不取 MD5）。</summary>
public sealed class ExpressionKeyResolver(IKeyExpressionEvaluator? evaluator = null) : IKeyResolver
{
    public string Resolve(KeyContext key, string keyArg)
    {
        if (evaluator is null)
        {
            throw new InvalidOperationException("使用 ExpressionKeyResolver 需要先在 DI 中注册 IKeyExpressionEvaluator");
        }
        return evaluator.Evaluate(key, keyArg);
    }
}
