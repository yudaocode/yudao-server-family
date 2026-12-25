using System.Buffers;
using System.Text;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.WebUtilities;
using Microsoft.Net.Http.Headers;
using Yudao.Framework.Common.Exceptions;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// 按 Servlet/Tomcat 语义解析 multipart/form-data 请求体，替代 ASP.NET 自带的 <c>ReadFormAsync</c>（同 Go <c>multipartFormOf</c>）。
/// <list type="bullet">
/// <item>Content-Type 以 <c>multipart/form-data</c> 开头（不区分大小写）就解析，任意 HTTP 方法（Spring StandardServletMultipartResolver#isMultipart
/// 按前缀认定，Tomcat 先判 multipart、后判 parseBodyMethods）；每个请求只解析一次，结果（含失败）缓存在 <c>HttpContext.Items</c>。</item>
/// <item>只有合法的顶层表单部件算数：<c>Content-Disposition</c> 以 <c>form-data</c> 开头且 <c>name</c> 有值（<see cref="TomcatDisposition"/>），
/// 其余部件（没有 Content-Disposition、<c>attachment</c>、没有 name）跳过、不计部件数；带 name 且 Content-Type 为 multipart/mixed 的部件在 Tomcat 里
/// 展开为同名的多个文件，这里不支持，整个跳过。</item>
/// <item>表单部件没有 <c>filename</c> 参数的是参数（按字节原样取，UTF-8 按 Java 替换规则解码）；带 <c>filename</c> 的（包括 <c>filename=""</c>
/// 和没有值）是文件，不是参数。ASP.NET 的 IsFileDisposition 把 <c>filename=""</c> 当字段，所以不用它。</item>
/// <item>Tomcat 读完全部部件后，Spring 再对每个表单部件执行 ContentDisposition#parse（<see cref="SpringContentDisposition.IsValid"/>），失败时
/// 整个请求按 MultipartException 失败，但前提是 Tomcat 先读完、没有超限，所以记下第一个不合法的部件、读到结尾再报。</item>
/// <item>上限取固定 Java 的实际配置：整个请求 32 MiB（声明的 Content-Length 超过时不读，长度未知时按流式计数）、每个部件 16 MiB
/// （spring.servlet.multipart.max-file-size），Tomcat Connector 默认的部件数 50（第 51 个合法表单部件即失败）、部件头 512 字节、
/// 文本字段合计 2 MiB（maxPostSize，每个字段按 name 字节数 + 1 + value 字节数 + 1 累加）。</item>
/// <item>解析失败时没有任何 multipart 参数（参数表只剩查询串），已写的临时文件立即删除；超限或格式错误按 <see cref="CheckAsync"/>
/// 在 DispatcherServlet#checkMultipart 的位置报错。</item>
/// </list>
/// </summary>
public static class ServletMultipart
{
    /// <summary>整个请求的上限（spring.servlet.multipart.max-request-size 32MB）。</summary>
    internal const long MaxRequestBytes = 32L << 20;

    /// <summary>单个部件的上限（spring.servlet.multipart.max-file-size 16MB）。</summary>
    internal const long MaxItemBytes = 16L << 20;

    /// <summary>表单部件数上限（Tomcat Connector maxPartCount 默认 50）。</summary>
    internal const int MaxParts = 50;

    /// <summary>部件头的字节数上限（Tomcat maxPartHeaderSize 512，含结尾的空行）。</summary>
    internal const int MaxHeaderBytes = 512;

    /// <summary>文本字段合计的字节数上限（Tomcat maxPostSize 2 MiB，只算文本字段）。</summary>
    internal const long MaxPostSize = 2L << 20;

    /// <summary>MultipartReader 自身读部件头的硬上限，防止超长的头占满内存；超出同样按超限。</summary>
    private const int HeaderReadLimit = 8192;

    /// <summary>MultipartReader 的读缓冲（须大于 boundary 长度 + 8）。</summary>
    private const int ReaderBufferSize = 4096;

    private const string ItemsKey = "yudao.multipartForm";

    /// <summary>
    /// Content-Type 是否以 <c>multipart/form-data</c> 开头（不区分大小写）。
    /// </summary>
    public static bool IsMultipart(HttpRequest request) =>
        request.ContentType?.StartsWith("multipart/form-data", StringComparison.OrdinalIgnoreCase) == true;

    /// <summary>
    /// 解析并缓存本次请求的 multipart 内容（只解析一次）。不是 multipart 请求时返回 null；解析失败或超出上限时
    /// <see cref="MultipartForm.Failure"/> 不为 None，且不含任何参数与文件。内容随响应释放（<c>RegisterForDispose</c>）。
    /// </summary>
    public static Task<MultipartForm?> GetAsync(HttpContext context)
    {
        if (context.Items.TryGetValue(ItemsKey, out var cached))
        {
            return (Task<MultipartForm?>)cached!;
        }
        Task<MultipartForm?> task = IsMultipart(context.Request) ? ParseAsync(context) : Task.FromResult<MultipartForm?>(null);
        context.Items[ItemsKey] = task;
        return task;
    }

    /// <summary>
    /// DispatcherServlet#checkMultipart（StandardServletMultipartResolver 立即解析）：multipart/form-data 请求解析失败时，在查找处理器之前报错；
    /// 之前的过滤器（认证 401、TenantSecurityWebFilter）照常先执行，之后的 404、405、切换租户校验和处理器都不再执行。
    /// StandardMultipartHttpServletRequest#handleParseFailure 把超限类错误转成 MaxUploadSizeExceededException，GlobalExceptionHandler 返回 400
    /// 「上传文件过大，请调整后重试」（<see cref="ServiceException"/>）；其它格式错误是 MultipartException，按系统异常（抛出的异常文本只用固定
    /// 分类，不带请求原文）。
    /// </summary>
    public static async Task CheckAsync(HttpContext context)
    {
        if (await GetAsync(context).ConfigureAwait(false) is not { Failure: not MultipartFailure.None } form)
        {
            return;
        }
        Exception error = form.Failure switch
        {
            MultipartFailure.TooLarge => new ServiceException(GlobalErrorCodes.BadRequest.Code, "上传文件过大，请调整后重试"),
            MultipartFailure.MissingBoundary => new InvalidOperationException("multipart 请求缺少合法的 boundary"),
            MultipartFailure.InvalidDisposition =>
                new InvalidOperationException("multipart 部件的 Content-Disposition 无法按 Spring ContentDisposition 解析"),
            _ => new InvalidOperationException("multipart 请求体格式错误"),
        };
        throw error;
    }

    private static async Task<MultipartForm?> ParseAsync(HttpContext context)
    {
        var request = context.Request;
        // FileItemIteratorImpl#init：声明的长度超过整包上限时不解析，直接失败；之后才取 boundary，取不到时失败
        if (request.ContentLength > MaxRequestBytes)
        {
            return new MultipartForm(MultipartFailure.TooLarge);
        }
        var boundary = BoundaryOf(request.ContentType!);
        if (boundary is null)
        {
            return new MultipartForm(MultipartFailure.MissingBoundary);
        }
        var form = new MultipartForm();
        context.Response.RegisterForDispose(form);
        var counter = new CountingStream(request.Body, MaxRequestBytes);
        MultipartFailure failure;
        try
        {
            failure = await ReadAsync(form, boundary, counter, context.RequestAborted).ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is InvalidDataException or IOException)
        {
            failure = IsLimit(exception, counter) ? MultipartFailure.TooLarge : MultipartFailure.Malformed;
        }
        if (failure == MultipartFailure.None)
        {
            return form;
        }
        form.Dispose();
        return new MultipartForm(failure);
    }

    /// <summary>
    /// Content-Type 的 boundary 参数；参数不合法或 boundary 为空时返回 null（同 Go mime.ParseMediaType 失败按缺 boundary 处理）。
    /// </summary>
    private static string? BoundaryOf(string contentType)
    {
        if (!MediaTypeHeaderValue.TryParse(contentType, out var mediaType))
        {
            return null;
        }
        var boundary = HeaderUtilities.RemoveQuotes(mediaType.Boundary).Value;
        return string.IsNullOrEmpty(boundary) ? null : boundary;
    }

    /// <summary>
    /// 超限类的读取错误：整包计数超限、Kestrel 请求体上限（413）、MultipartReader 的部件头硬上限。
    /// </summary>
    private static bool IsLimit(Exception exception, CountingStream counter) =>
        counter.Exceeded
        || exception is BadHttpRequestException { StatusCode: StatusCodes.Status413PayloadTooLarge }
        || (exception is InvalidDataException invalid
            && invalid.Message.Contains("limit", StringComparison.OrdinalIgnoreCase)
            && invalid.Message.Contains("exceeded", StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// 逐个读取部件，规则见类说明。成功返回 None；读取过程中的流错误以异常抛出，由调用方归类。
    /// </summary>
    private static async Task<MultipartFailure> ReadAsync(MultipartForm form, string boundary, CountingStream body, CancellationToken cancellationToken)
    {
        var reader = new MultipartReader(boundary, body, Math.Max(ReaderBufferSize, boundary.Length + 16))
        {
            HeadersCountLimit = int.MaxValue,
            HeadersLengthLimit = HeaderReadLimit,
        };
        var dispositionInvalid = false;
        var count = 0;
        long postSize = 0;
        for (var first = true; ; first = false)
        {
            MultipartSection? section;
            try
            {
                section = await reader.ReadNextSectionAsync(cancellationToken).ConfigureAwait(false);
            }
            catch (Exception exception) when (first && body.Total == 0 && exception is InvalidDataException or IOException)
            {
                // 空请求体：Tomcat skipPreamble 读不到分隔符时视为没有部件，不是错误
                return MultipartFailure.None;
            }
            if (section is null)
            {
                return dispositionInvalid ? MultipartFailure.InvalidDisposition : MultipartFailure.None;
            }
            if (HeaderBytes(section) > MaxHeaderBytes)
            {
                return MultipartFailure.TooLarge;
            }
            var disposition = HeaderValue(section, HeaderNames.ContentDisposition);
            if (!TomcatDisposition.TryParseFormData(disposition, out var part)
                || HeaderValue(section, HeaderNames.ContentType).StartsWith("multipart/mixed", StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }
            if (!dispositionInvalid && !SpringContentDisposition.IsValid(disposition))
            {
                dispositionInvalid = true;
            }
            if (count >= MaxParts)
            {
                return MultipartFailure.TooLarge;
            }
            count++;
            if (part.IsFile)
            {
                var file = form.AddFile(part.Name, SpringContentDisposition.FileName(disposition));
                if (!await file.FillAsync(section.Body, MaxItemBytes, cancellationToken).ConfigureAwait(false))
                {
                    return MultipartFailure.TooLarge;
                }
                continue;
            }
            using var value = new MemoryStream();
            if (!await CopyLimitedAsync(section.Body, value, MaxItemBytes, cancellationToken).ConfigureAwait(false))
            {
                return MultipartFailure.TooLarge;
            }
            postSize += Encoding.UTF8.GetByteCount(part.Name) + 1 + value.Length + 1;
            if (postSize > MaxPostSize)
            {
                return MultipartFailure.TooLarge;
            }
            form.AddValue(part.Name, Encoding.UTF8.GetString(value.GetBuffer(), 0, (int)value.Length));
        }
    }

    private static string HeaderValue(MultipartSection section, string name) =>
        section.Headers is { } headers && headers.TryGetValue(name, out var values) && values.Count > 0 ? values[0] ?? "" : "";

    /// <summary>
    /// 部件头的字节数：<c>名称: 值\r\n</c> 逐项累加，再加结尾空行的 2 个字节（Tomcat MultipartStream#readHeaders 逐字节计到空行结束）。
    /// </summary>
    private static long HeaderBytes(MultipartSection section)
    {
        long size = 2;
        if (section.Headers is not { } headers)
        {
            return size;
        }
        foreach (var (key, values) in headers)
        {
            foreach (var value in values)
            {
                size += Encoding.UTF8.GetByteCount(key) + 2 + Encoding.UTF8.GetByteCount(value ?? "") + 2;
            }
        }
        return size;
    }

    private static async Task<bool> CopyLimitedAsync(Stream source, Stream destination, long limit, CancellationToken cancellationToken)
    {
        var buffer = ArrayPool<byte>.Shared.Rent(81920);
        try
        {
            long total = 0;
            int read;
            while ((read = await source.ReadAsync(buffer.AsMemory(), cancellationToken).ConfigureAwait(false)) > 0)
            {
                total += read;
                if (total > limit)
                {
                    return false;
                }
                await destination.WriteAsync(buffer.AsMemory(0, read), cancellationToken).ConfigureAwait(false);
            }
            return true;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
    }

    /// <summary>
    /// 统计读到的字节数，超过上限时抛 IOException（对应 Go http.MaxBytesReader）。
    /// </summary>
    private sealed class CountingStream(Stream inner, long limit) : Stream
    {
        public long Total { get; private set; }

        public bool Exceeded { get; private set; }

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            var read = await inner.ReadAsync(buffer, cancellationToken).ConfigureAwait(false);
            Total += read;
            if (Total > limit)
            {
                Exceeded = true;
                throw new IOException("multipart 请求体超出上限");
            }
            return read;
        }

        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override void Flush()
        {
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
