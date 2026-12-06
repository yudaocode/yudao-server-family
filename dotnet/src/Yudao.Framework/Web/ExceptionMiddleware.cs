using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common;

namespace Yudao.Framework.Web;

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
            context.Response.Clear();
            await ApiResponses.WriteErrorAsync(context, exception.Code, exception.Message).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (context.RequestAborted.IsCancellationRequested)
        {
            // 客户端已断开，不再写响应
        }
        catch (Exception exception) when (!context.Response.HasStarted)
        {
            // 日志只记路径，不带查询串（可能含令牌）
            LogSystemError(logger, exception, context.Request.Method, context.Request.Path.Value ?? "");
            context.Response.Clear();
            await ApiResponses.WriteErrorAsync(context, GlobalErrorCodes.InternalServerError).ConfigureAwait(false);
        }
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "系统异常 method={Method} path={Path}")]
    private static partial void LogSystemError(ILogger logger, Exception exception, string method, string path);
}
