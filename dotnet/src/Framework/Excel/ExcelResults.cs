using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导出的下载响应，对应 Java <c>ExcelUtils#write</c> 设置响应的部分（<c>ServletUtils#writeAttachment</c>）：
/// Java 在响应写出后设置文件头，实际响应没有 <c>Content-Type</c> 与 <c>Content-Disposition</c>。
/// </summary>
public static class ExcelResults
{
    /// <summary>已经生成好的文件内容。文件名沿用 Java 的 <c>.xls</c>，内容是 xlsx。</summary>
    public static IActionResult Download(string filename, byte[] content)
    {
        ArgumentNullException.ThrowIfNull(content);
        _ = filename;
        return new ExcelFileResult(_ => Task.FromResult(content));
    }

    /// <summary>
    /// 延迟生成文件内容：先生成再写响应头，生成失败时异常在写头之前抛出，走统一的 500 JSON（Java 同样先写流再设头）。
    /// HEAD 请求不生成文件，只写头。
    /// </summary>
    public static IActionResult Download(string filename, Func<CancellationToken, Task<byte[]>> content)
    {
        ArgumentNullException.ThrowIfNull(content);
        _ = filename;
        return new ExcelFileResult(content);
    }

    private sealed class ExcelFileResult(Func<CancellationToken, Task<byte[]>> content) : IActionResult
    {
        public async Task ExecuteResultAsync(ActionContext context)
        {
            var http = context.HttpContext;
            var response = http.Response;
            var cancellationToken = http.RequestAborted;
            byte[]? bytes = null;
            if (!HttpMethods.IsHead(http.Request.Method))
            {
                bytes = await content(cancellationToken).ConfigureAwait(false);
            }
            response.StatusCode = StatusCodes.Status200OK;
            if (bytes is not null)
            {
                response.ContentLength = bytes.Length;
                await response.Body.WriteAsync(bytes, cancellationToken).ConfigureAwait(false);
            }
        }
    }
}
