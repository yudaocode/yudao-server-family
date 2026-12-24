namespace Yudao.Framework.Common.Pojo;

/// <summary>
/// 不看 data 类型时读取统一响应的结果码与提示（API 访问日志记录 result_code、result_msg）。
/// </summary>
public interface ICommonResult
{
    int Code { get; }

    string Msg { get; }
}

/// <summary>
/// 统一响应，对应 Java CommonResult，空值照常输出 null。键序是 code、data、msg，Java 是 code、msg、data；JSON 对象无序，不影响调用方。
/// </summary>
public sealed class CommonResult<T> : ICommonResult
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
