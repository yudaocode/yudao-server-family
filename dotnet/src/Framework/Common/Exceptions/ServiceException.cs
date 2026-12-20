using System.Text;

namespace Yudao.Framework.Common.Exceptions;

/// <summary>
/// 业务异常，对应 Java ServiceException：由异常中间件转成 HTTP 200 加 code / msg。
/// </summary>
public sealed class ServiceException : Exception
{
    public ServiceException(int code, string msg) : base(msg)
    {
        Code = code;
    }

    public int Code { get; }

    /// <summary>
    /// 按错误码构造，文案里的 {} 依次替换为参数（Java ServiceExceptionUtil.exception）。
    /// </summary>
    public static ServiceException Of(ErrorCode code, params object?[] args) => new(code.Code, Format(code.Msg, args));

    /// <summary>
    /// 校验失败：请求参数不正确:{message}。
    /// </summary>
    public static ServiceException InvalidParam(string message) =>
        new(GlobalErrorCodes.BadRequest.Code, "请求参数不正确:" + message);

    /// <summary>
    /// 对应 MissingServletRequestParameterException：请求参数缺失:{name}。
    /// </summary>
    public static ServiceException MissingParam(string name) =>
        new(GlobalErrorCodes.BadRequest.Code, "请求参数缺失:" + name);

    /// <summary>
    /// 对应 HttpMessageNotReadableException 的类型错误分支：请求参数类型错误[:{detail}]。
    /// </summary>
    public static ServiceException TypeMismatch(string? detail) =>
        new(GlobalErrorCodes.BadRequest.Code, detail is null ? "请求参数类型错误" : "请求参数类型错误:" + detail);

    /// <summary>
    /// Java ServiceExceptionUtil#doFormat：按顺序把 {} 替换成参数，参数不够时保留原样。
    /// </summary>
    internal static string Format(string pattern, object?[] args)
    {
        if (args.Length == 0)
        {
            return pattern;
        }
        var builder = new StringBuilder(pattern.Length + 16);
        var start = 0;
        foreach (var arg in args)
        {
            var index = pattern.IndexOf("{}", start, StringComparison.Ordinal);
            if (index < 0)
            {
                break;
            }
            builder.Append(pattern, start, index - start).Append(arg switch
            {
                null => "null",
                bool value => value ? "true" : "false",
                _ => Convert.ToString(arg, System.Globalization.CultureInfo.InvariantCulture),
            });
            start = index + 2;
        }
        builder.Append(pattern, start, pattern.Length - start);
        return builder.ToString();
    }
}
