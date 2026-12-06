namespace Yudao.Framework.ApiLog;

/// <summary>
/// 应用日志里记录异常用的安全文本：由外到内每层的类型全名、驱动错误号与调用栈，不含消息原文（同错误日志的
/// <c>exception_stack_trace</c>，见 dotnet/AGENTS.md 第 13 节「API 日志的家族防御取舍」）。
/// 不把异常对象交给 ILogger：消息可能带请求值、SQL 参数、驱动回显的数据或 Redis 键里的令牌。Framework 与各模块的应用日志都经这一个入口，
/// <c>ArchitectureTests.LoggerMessagesTakeNoException</c> 守住 <c>[LoggerMessage]</c> 不带异常参数。
/// </summary>
public static class SafeExceptionText
{
    public static string Of(Exception exception) => ApiLogExceptions.SafeStackTrace(exception);
}
