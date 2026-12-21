using Microsoft.AspNetCore.Mvc.Formatters;
using Microsoft.Net.Http.Headers;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;

namespace Yudao.Framework.Web.Json;

/// <summary>
/// <c>@RequestBody</c> 的读取：接管全部请求体参数，按 <see cref="JsonBody"/> 的 Jackson 规则解析。
/// 类型错误抛 <see cref="ServiceException"/>（400），语法错误等其它异常原样抛出，由异常中间件按系统异常处理。
/// </summary>
internal sealed class JsonInputFormatter : InputFormatter, IInputFormatterExceptionPolicy
{
    /// <summary>
    /// JSON 请求体上限 32 MiB（家族统一，Java 没有同值限制，见 dotnet/AGENTS.md「与 Java 的差异」）。
    /// </summary>
    internal const int MaxBodyBytes = 32 * 1024 * 1024;

    private readonly AppClock _clock;

    public JsonInputFormatter(AppClock clock)
    {
        _clock = clock;
        SupportedMediaTypes.Add("application/json");
    }

    /// <summary>
    /// 只有 InputFormatterException 记入 ModelState；业务异常与语法错误原样抛出，交给异常中间件。
    /// </summary>
    public InputFormatterExceptionPolicy ExceptionPolicy => InputFormatterExceptionPolicy.MalformedInputExceptions;

    public override bool CanRead(InputFormatterContext context) => true;

    public override async Task<InputFormatterResult> ReadAsync(InputFormatterContext context)
    {
        var request = context.HttpContext.Request;
        if (!IsJson(request.ContentType))
        {
            var noContentType = string.IsNullOrEmpty(request.ContentType);
            // AbstractMessageConverterMethodArgumentResolver#readWithMessageConverters：没有 Content-Type 且没有请求体时按请求体缺失
            // （@RequestBody 必填，HttpMessageNotReadableException），有请求体时才是 415
            if (noContentType && !await HasBodyAsync(request, context.HttpContext.RequestAborted).ConfigureAwait(false))
            {
                throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "请求参数类型错误: request body 缺失");
            }
            // Spring 对缺失的 Content-Type 按 application/octet-stream 处理
            var shown = noContentType ? "application/octet-stream" : request.ContentType;
            throw new ServiceException(GlobalErrorCodes.BadRequest.Code, $"请求类型不正确:Content-Type '{shown}' is not supported");
        }
        if (request.ContentLength > MaxBodyBytes)
        {
            throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "请求体过大，请调整后重试");
        }
        using var buffer = new MemoryStream();
        var chunk = new byte[16 * 1024];
        int read;
        while ((read = await request.Body.ReadAsync(chunk, context.HttpContext.RequestAborted).ConfigureAwait(false)) > 0)
        {
            if (buffer.Length + read > MaxBodyBytes)
            {
                throw new ServiceException(GlobalErrorCodes.BadRequest.Code, "请求体过大，请调整后重试");
            }
            await buffer.WriteAsync(chunk.AsMemory(0, read), context.HttpContext.RequestAborted).ConfigureAwait(false);
        }
        var model = JsonBody.Read(context.ModelType, buffer.GetBuffer().AsSpan(0, (int)buffer.Length), _clock.TimeZone);
        return await InputFormatterResult.SuccessAsync(model).ConfigureAwait(false);
    }

    public override Task<InputFormatterResult> ReadRequestBodyAsync(InputFormatterContext context) =>
        throw new NotSupportedException("由 ReadAsync 处理");

    /// <summary>EmptyBodyCheckingHttpInputMessage：Content-Length 为 0 时没有请求体，否则试读一个字节（之后不再读这个请求体）。</summary>
    private static async Task<bool> HasBodyAsync(Microsoft.AspNetCore.Http.HttpRequest request, CancellationToken cancellationToken)
    {
        if (request.ContentLength == 0)
        {
            return false;
        }
        var probe = new byte[1];
        return await request.Body.ReadAsync(probe, cancellationToken).ConfigureAwait(false) > 0;
    }

    private static bool IsJson(string? contentType)
    {
        if (!MediaTypeHeaderValue.TryParse(contentType, out var mediaType))
        {
            return false;
        }
        var type = mediaType.MediaType.Value ?? "";
        return type.Equals("application/json", StringComparison.OrdinalIgnoreCase)
            || (type.StartsWith("application/", StringComparison.OrdinalIgnoreCase)
                && type.EndsWith("+json", StringComparison.OrdinalIgnoreCase));
    }
}
