using System.Globalization;

namespace Yudao.Framework.Protection;

/// <summary>
/// 解析 Key 所需的调用信息，对应 Java 的 JoinPoint 加上 WebFrameworkUtils、ServletUtils 取到的请求信息。
/// </summary>
public sealed record KeyContext
{
    /// <summary>
    /// 对应 <c>joinPoint.getSignature().toString()</c>：同一个方法必须始终得到同一个字符串。
    /// </summary>
    public required string Method { get; init; }

    /// <summary>参与 Key 的方法实参，按形参声明顺序；请求、响应、上传文件、服务注入这类参数为 null（拼接时是空串）。</summary>
    public IReadOnlyList<object?> Args { get; init; } = [];

    /// <summary>与 <see cref="Args"/> 一一对应的形参名，表达式解析器按名取值（Java SpEL 的 <c>#名称</c>）。</summary>
    public IReadOnlyList<string> ParameterNames { get; init; } = [];

    /// <summary>登录用户编号，未登录为 null（拼进 Key 时与 Java 一样是 <c>null</c>）。</summary>
    public long? LoginUserId { get; init; }

    /// <summary>登录用户类型，未登录为 null。</summary>
    public int? LoginUserType { get; init; }

    /// <summary>客户端 IP，没有请求时为 null。</summary>
    public string? ClientIp { get; init; }

    /// <summary>方法参数的拼接，对应 Java <c>StrUtils#joinMethodArgs</c>。</summary>
    public string ArgsText => ProtectionKeys.JoinArgs(Args);

    /// <summary>用户编号加用户类型的拼接（Java 的 Long、Integer 字符串拼接，null 为 <c>null</c>）。</summary>
    public string UserPart =>
        (LoginUserId?.ToString(CultureInfo.InvariantCulture) ?? "null") + (LoginUserType?.ToString(CultureInfo.InvariantCulture) ?? "null");

    /// <summary>客户端 IP，没有请求时为 <c>null</c>。</summary>
    public string ClientIpPart => ClientIp ?? "null";
}
