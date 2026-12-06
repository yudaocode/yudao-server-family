namespace Yudao.Framework.Common;

/// <summary>
/// 统一响应，对应 Java CommonResult：字段顺序与 Jackson 输出一致（code、data、msg），空值照常输出 null。
/// </summary>
public sealed class CommonResult<T>
{
    public int Code { get; init; }

    public T? Data { get; init; }

    public string Msg { get; init; } = "";
}

/// <summary>
/// 错误响应：data 恒为 null。
/// </summary>
public static class CommonResult
{
    public static CommonResult<object> Error(int code, string msg) => new() { Code = code, Data = null, Msg = msg };

    /// <summary>成功响应：code 0，msg 为空串，空值照常输出 null。</summary>
    public static CommonResult<T> Success<T>(T? data) => new() { Code = 0, Data = data, Msg = "" };
}
