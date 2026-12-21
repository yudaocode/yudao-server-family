namespace Yudao.Framework.Common.Exceptions;

/// <summary>
/// 标记消息是固定文案、不含请求值的异常：错误日志与应用日志的安全摘要在类型简称后带上消息（「类型: 消息」），其余异常只记类型简称
/// （见 dotnet/AGENTS.md 第 13 节「API 日志的家族防御取舍」）。只给自己构造、文案写死的异常加标记。
/// </summary>
public static class SafeMessage
{
    private const string Key = "Yudao.SafeMessage";

    /// <summary>给异常加标记并原样返回，便于 <c>throw SafeMessage.Mark(new FormatException("…"))</c>。</summary>
    public static T Mark<T>(T exception) where T : Exception
    {
        ArgumentNullException.ThrowIfNull(exception);
        exception.Data[Key] = true;
        return exception;
    }

    /// <summary>异常是否带有 <see cref="Mark{T}"/> 的标记。</summary>
    public static bool IsMarked(Exception exception)
    {
        ArgumentNullException.ThrowIfNull(exception);
        return exception.Data[Key] is true;
    }
}
