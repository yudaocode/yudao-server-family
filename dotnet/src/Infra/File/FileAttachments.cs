using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Module.Infra.File.FileType;

namespace Yudao.Module.Infra.File;

/// <summary>
/// FileTypeUtils#writeAttachment(HttpServletResponse, String, InputStream)：类型按头部内容与文件名识别，内容本身是 SVG、HTML、XML 等可执行
/// 脚本的类型时以内容为准；普通图片 inline，其它 attachment，可执行脚本的类型另加 <c>Content-Security-Policy: sandbox</c>。流式输出，
/// 不设 Content-Length、Accept-Ranges，不支持 Range（带 Range 也返回完整内容）。HEAD 的响应体由 Kestrel 丢弃。
/// </summary>
internal static partial class FileAttachments
{
    public static async Task WriteAsync(HttpResponse response, string filename, Stream content, ILogger logger, CancellationToken cancellationToken)
    {
        var head = await FileService.ReadHeadAsync(content, cancellationToken).ConfigureAwait(false);
        var mimeType = FileTypeUtils.GetMimeType(head, filename);
        var contentMimeType = FileTypeUtils.GetMimeType(head, null);
        if (!FileTypeUtils.IsScriptable(mimeType) && FileTypeUtils.IsScriptable(contentMimeType))
        {
            mimeType = contentMimeType;
        }
        response.StatusCode = StatusCodes.Status200OK;
        response.ContentType = mimeType.Contains("charset=", StringComparison.OrdinalIgnoreCase)
            ? mimeType
            : mimeType + ";charset=UTF-8";
        response.Headers["X-Content-Type-Options"] = "nosniff";
        if (FileTypeUtils.IsImage(mimeType) && !FileTypeUtils.IsScriptable(mimeType))
        {
            response.Headers.ContentDisposition = FilePaths.ContentDisposition("inline", filename);
        }
        else
        {
            response.Headers.ContentDisposition = FilePaths.ContentDisposition("attachment", filename);
            if (FileTypeUtils.IsScriptable(mimeType))
            {
                response.Headers.ContentSecurityPolicy = "sandbox";
            }
        }
        try
        {
            await response.Body.WriteAsync(head, cancellationToken).ConfigureAwait(false);
            await content.CopyToAsync(response.Body, cancellationToken).ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is IOException or OperationCanceledException)
        {
            // 响应头已经发出，不能再改成错误响应：只记安全摘要（不记异常对象），连接随之结束
            LogWriteInterrupted(logger, SafeExceptionText.Of(exception));
            response.HttpContext.Abort();
        }
    }

    [LoggerMessage(Level = LogLevel.Warning, Message = "输出文件中断 error={Error}")]
    private static partial void LogWriteInterrupted(ILogger logger, string error);
}
