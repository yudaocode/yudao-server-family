using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.Web.Exceptions;

/// <summary>
/// 对应 Java GlobalExceptionHandler：业务异常原样返回 code / msg，其它异常记日志后返回 500「系统异常」，
/// 都是 HTTP 200，不返回 ProblemDetails。只处理抛出的异常；认证、授权的拒绝由各自的处理器直接写出。
/// </summary>
internal sealed partial class ExceptionMiddleware(RequestDelegate next, ILogger<ExceptionMiddleware> logger)
{
    public async Task InvokeAsync(HttpContext context)
    {
        try
        {
            await next(context).ConfigureAwait(false);
        }
        catch (ServiceException exception) when (!context.Response.HasStarted)
        {
            await WriteServiceErrorAsync(context, exception).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (context.RequestAborted.IsCancellationRequested)
        {
            // 客户端已断开，不再写响应
        }
        catch (Exception exception) when (!context.Response.HasStarted && IsUploadTooLarge(context.Request, exception))
        {
            // maxUploadSizeExceededExceptionHandler：multipart 超出上限（单个部分 16 MiB、整个请求 32 MiB）时 400，不记错误日志
            await WriteServiceErrorAsync(context, new ServiceException(GlobalErrorCodes.BadRequest.Code, "上传文件过大，请调整后重试"))
                .ConfigureAwait(false);
        }
        catch (Exception exception) when (!context.Response.HasStarted && exception.InnerException is ServiceException cause)
        {
            // defaultExceptionHandler：直接原因是 ServiceException 时按业务异常返回，不记错误日志
            await WriteServiceErrorAsync(context, cause).ConfigureAwait(false);
        }
        catch (Exception exception) when (!context.Response.HasStarted)
        {
            // 日志只记路径，不带查询串（可能含令牌）；异常只记安全摘要与调用栈，与错误日志表同一份文本
            LogSystemError(logger, context.Request.Method, context.Request.Path.Value ?? "", SafeExceptionText.Of(exception));
            try
            {
                await ApiLogRequests.SubmitErrorAsync(context, exception).ConfigureAwait(false);
            }
#pragma warning disable CA1031 // 错误日志组装失败只记应用日志，照常返回系统异常
            catch (Exception logException)
#pragma warning restore CA1031
            {
                LogErrorLogFailed(logger, context.Request.Method, context.Request.Path.Value ?? "", SafeExceptionText.Of(logException));
            }
            context.Response.Clear();
            await ApiResponses.WriteErrorAsync(context, GlobalErrorCodes.InternalServerError).ConfigureAwait(false);
        }
    }

    /// <summary>
    /// multipart 请求读取时超出上限：ASP.NET 表单的各项上限（<see cref="Microsoft.AspNetCore.Http.Features.FormOptions"/>，单个部分
    /// 16 MiB 对应 spring.servlet.multipart.max-file-size）抛 InvalidDataException，Kestrel 的请求体上限（32 MiB）抛 413 的
    /// BadHttpRequestException。Spring 把含 exceed/limit 与 size/length/count 的 multipart 失败转成 MaxUploadSizeExceededException。
    /// 其它格式错误照常按系统异常。
    /// </summary>
    internal static bool IsUploadTooLarge(HttpRequest request, Exception exception)
    {
        if (request.ContentType is not { } contentType || !contentType.StartsWith("multipart/form-data", StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }
        return exception switch
        {
            BadHttpRequestException bad => bad.StatusCode == StatusCodes.Status413PayloadTooLarge,
            InvalidDataException invalid => invalid.Message.Contains("limit", StringComparison.OrdinalIgnoreCase)
                && invalid.Message.Contains("exceeded", StringComparison.OrdinalIgnoreCase),
            _ => false,
        };
    }

    /// <summary>serviceExceptionHandler：错误码是成功码（0）时不能输出成功，按系统异常返回。</summary>
    private static Task WriteServiceErrorAsync(HttpContext context, ServiceException exception)
    {
        context.Response.Clear();
        return exception.Code == 0
            ? ApiResponses.WriteErrorAsync(context, GlobalErrorCodes.InternalServerError)
            : ApiResponses.WriteErrorAsync(context, exception.Code, exception.Message);
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "系统异常 method={Method} path={Path} error={Error}")]
    private static partial void LogSystemError(ILogger logger, string method, string path, string error);

    [LoggerMessage(Level = LogLevel.Error, Message = "组装 API 错误日志失败 method={Method} path={Path} error={Error}")]
    private static partial void LogErrorLogFailed(ILogger logger, string method, string path, string error);
}
