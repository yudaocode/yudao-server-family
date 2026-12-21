using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Excel;

/// <summary>
/// 导出的下载响应，对应 Java <c>ExcelUtils#write</c> 设置响应的部分（<c>ServletUtils#writeAttachment</c>）：
/// <c>Content-Disposition: attachment;filename=</c> 加 <c>URLEncoder#encode</c>（空格为 <c>+</c>），
/// <c>Content-Type: application/vnd.ms-excel;charset=UTF-8</c>。
/// 响应头直接写原文，不能用 <c>File(bytes, contentType)</c>（会被规范化成 <c>; charset=utf-8</c>）。
/// </summary>
public static class ExcelResults
{
    /// <summary>响应的 Content-Type（原文）。</summary>
    public const string ContentType = "application/vnd.ms-excel;charset=UTF-8";

    /// <summary>已经生成好的文件内容。文件名沿用 Java 的 <c>.xls</c>，内容是 xlsx。</summary>
    public static IActionResult Download(string filename, byte[] content)
    {
        ArgumentNullException.ThrowIfNull(content);
        return new ExcelFileResult(filename, _ => Task.FromResult(content));
    }

    /// <summary>
    /// 延迟生成文件内容：先生成再写响应头，生成失败时异常在写头之前抛出，走统一的 500 JSON（Java 同样先写流再设头）。
    /// HEAD 请求不生成文件，只写头。
    /// </summary>
    public static IActionResult Download(string filename, Func<CancellationToken, Task<byte[]>> content)
    {
        ArgumentNullException.ThrowIfNull(content);
        return new ExcelFileResult(filename, content);
    }

    private sealed class ExcelFileResult(string filename, Func<CancellationToken, Task<byte[]>> content) : IActionResult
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
            response.Headers["Content-Disposition"] = "attachment;filename=" + StringUtils.UrlEncode(filename);
            response.ContentType = ContentType;
            if (bytes is not null)
            {
                response.ContentLength = bytes.Length;
                await response.Body.WriteAsync(bytes, cancellationToken).ConfigureAwait(false);
            }
        }
    }
}
