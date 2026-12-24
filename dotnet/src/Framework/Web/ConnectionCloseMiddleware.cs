using Microsoft.AspNetCore.Http;
using Microsoft.Net.Http.Headers;

namespace Yudao.Framework.Web;

/// <summary>
/// HTTP/1.1 请求带 <c>Connection: close</c> 时不用分块传输：Kestrel 对没有 Content-Length 的响应总是分块，
/// 这里把响应体先缓存在内存里，处理结束后补上 Content-Length 一次写出，客户端读到关闭为止得到的就是原始响应体
/// （公共 E2E test_auth_regressions 的 raw_post 这样读）。传输方式与 Java 不同，解析后的内容相同：
/// 固定 Java 的 Tomcat 10.1.55 实跑对这样的请求照样分块。
/// SSE（<c>text/event-stream</c>）与超过 <see cref="BufferLimit"/> 的响应改为直接写出（与不缓存时相同），WebSocket 握手不经过这里。
/// </summary>
internal sealed class ConnectionCloseMiddleware(RequestDelegate next)
{
    /// <summary>缓存上限：超过后照常流式写出（分块）。</summary>
    internal const int BufferLimit = 4 * 1024 * 1024;

    public async Task InvokeAsync(HttpContext context)
    {
        if (!RequestsClose(context.Request) || context.WebSockets.IsWebSocketRequest)
        {
            await next(context).ConfigureAwait(false);
            return;
        }
        var original = context.Response.Body;
        var buffered = new CloseDelimitedStream(original, context.Response);
        context.Response.Body = buffered;
        try
        {
            await next(context).ConfigureAwait(false);
            // 客户端已断开时 Kestrel 丢弃写出的内容，不用取消令牌（避免处理结束后再抛取消异常）
            await buffered.CompleteAsync(CancellationToken.None).ConfigureAwait(false);
        }
        finally
        {
            context.Response.Body = original;
            await buffered.DisposeAsync().ConfigureAwait(false);
        }
    }

    /// <summary>HTTP/1.1 且 Connection 头含 close 令牌（不区分大小写）。</summary>
    internal static bool RequestsClose(HttpRequest request)
    {
        if (!HttpProtocol.IsHttp11(request.Protocol))
        {
            return false;
        }
        foreach (var value in request.Headers.Connection)
        {
            foreach (var token in (value ?? "").Split(','))
            {
                if (token.Trim().Equals("close", StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
        }
        return false;
    }

    /// <summary>
    /// 先写内存、结束时补 Content-Length 的响应体。缓存期间可定位（<see cref="HttpResponse.Clear"/> 靠 SetLength(0) 清掉已写内容，
    /// 与直接写 Kestrel 时「已写出就不能再改」的效果对应：异常处理照常能改写成错误响应）。
    /// </summary>
    private sealed class CloseDelimitedStream(Stream inner, HttpResponse response) : Stream
    {
        private MemoryStream? buffer = new();

        public override bool CanRead => false;

        public override bool CanSeek => buffer is not null;

        public override bool CanWrite => true;

        public override long Length => buffer?.Length ?? throw new NotSupportedException();

        public override long Position
        {
            get => buffer?.Position ?? throw new NotSupportedException();
            set => (buffer ?? throw new NotSupportedException()).Position = value;
        }

        public override void Flush()
        {
            // 缓存期间的 flush 不提交响应；直接写出后同步 IO 由 Kestrel 决定是否允许
            if (buffer is null)
            {
                inner.Flush();
            }
        }

        public override Task FlushAsync(CancellationToken cancellationToken) =>
            buffer is null ? inner.FlushAsync(cancellationToken) : Task.CompletedTask;

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override long Seek(long offset, SeekOrigin origin) =>
            (buffer ?? throw new NotSupportedException()).Seek(offset, origin);

        public override void SetLength(long value) => (buffer ?? throw new NotSupportedException()).SetLength(value);

        public override void Write(byte[] buffer, int offset, int count)
        {
            if (this.buffer is not null && !ShouldStream(count))
            {
                this.buffer.Write(buffer, offset, count);
                return;
            }
            throw new InvalidOperationException("Synchronous operations are disallowed.");
        }

        public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            WriteAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override async ValueTask WriteAsync(ReadOnlyMemory<byte> data, CancellationToken cancellationToken = default)
        {
            if (buffer is not null && ShouldStream(data.Length))
            {
                await SwitchToStreamingAsync(cancellationToken).ConfigureAwait(false);
            }
            if (buffer is not null)
            {
                buffer.Write(data.Span);
                return;
            }
            await inner.WriteAsync(data, cancellationToken).ConfigureAwait(false);
        }

        /// <summary>处理结束：仍在缓存时补 Content-Length（没有显式长度与 Transfer-Encoding 时）后一次写出。</summary>
        public async Task CompleteAsync(CancellationToken cancellationToken)
        {
            if (buffer is not { } pending)
            {
                return;
            }
            buffer = null;
            if (!response.HasStarted && response.ContentLength is null && !response.Headers.ContainsKey(HeaderNames.TransferEncoding))
            {
                response.ContentLength = pending.Length;
            }
            if (pending.Length > 0)
            {
                await inner.WriteAsync(pending.GetBuffer().AsMemory(0, (int)pending.Length), cancellationToken).ConfigureAwait(false);
            }
            await pending.DisposeAsync().ConfigureAwait(false);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                buffer?.Dispose();
                buffer = null;
            }
            base.Dispose(disposing);
        }

        private bool ShouldStream(int incoming) =>
            buffer!.Length + incoming > BufferLimit
            || response.ContentType?.StartsWith("text/event-stream", StringComparison.OrdinalIgnoreCase) == true;

        private async Task SwitchToStreamingAsync(CancellationToken cancellationToken)
        {
            var pending = buffer!;
            buffer = null;
            if (pending.Length > 0)
            {
                await inner.WriteAsync(pending.GetBuffer().AsMemory(0, (int)pending.Length), cancellationToken).ConfigureAwait(false);
            }
            await pending.DisposeAsync().ConfigureAwait(false);
        }
    }
}
