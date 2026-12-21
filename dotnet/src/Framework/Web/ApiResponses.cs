using System.Text.Json;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Options;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;

namespace Yudao.Framework.Web;

/// <summary>
/// 在 MVC 之外（中间件、认证处理器）写出统一 JSON 响应：HTTP 200，Content-Type application/json。
/// </summary>
public static class ApiResponses
{
    public static Task WriteErrorAsync(HttpContext context, int code, string msg) =>
        WriteAsync(context, CommonResult.Error(code, msg));

    public static Task WriteErrorAsync(HttpContext context, ErrorCode code) => WriteErrorAsync(context, code.Code, code.Msg);

    public static async Task WriteAsync<T>(HttpContext context, CommonResult<T> result)
    {
        // 进入 DispatcherServlet 之后（GlobalExceptionHandler 的结果）才记入访问日志；过滤器直接写出的不记
        ApiLogState.RecordResult(context, result.Code, result.Msg);
        var options = context.RequestServices.GetRequiredService<IOptions<JsonOptions>>().Value.JsonSerializerOptions;
        context.Response.StatusCode = StatusCodes.Status200OK;
        context.Response.ContentType = "application/json";
        // 不用 RequestAborted：客户端已断开时 Kestrel 丢弃写出的内容，取消异常会让访问日志把已记下的处理结果改记成 500
        // （Java 写响应失败不改变 ApiAccessLogFilter 记下的结果，E2E test_client_disconnect_logs_actual_result）
        await JsonSerializer.SerializeAsync(context.Response.Body, result, options, CancellationToken.None).ConfigureAwait(false);
    }
}
