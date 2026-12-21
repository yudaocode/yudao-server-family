using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;

namespace Yudao.Framework.WebSocket;

/// <summary>
/// 给无效 UTF-8 的关闭帧补上 Tomcat 的关闭原因。ManagedWebSocket 收到无法按 UTF-8 解码的文本帧时以 1007 关闭、不带原因且不能配置；
/// Tomcat 10.1.55（WsFrameBase#processDataText）的关闭原因是 LocalStrings 的 wsFrame.invalidUtf8。这里在 UseWebSockets 之前替换
/// <c>/infra/ws</c> 请求的 <see cref="IHttpUpgradeFeature"/>，升级后的连接流把服务端发出的「1007、无原因」关闭帧改写为带原因的关闭帧；
/// 本服务自己不会以 1007 关闭，其余帧原样写出。
/// </summary>
internal sealed class InvalidUtf8CloseReasonMiddleware(RequestDelegate next)
{
    public Task InvokeAsync(HttpContext context)
    {
        var upgrade = context.Features.Get<IHttpUpgradeFeature>();
        if (upgrade is { IsUpgradableRequest: true } && context.Request.Path.Equals(WebSocketHandler.Path, StringComparison.Ordinal))
        {
            context.Features.Set<IHttpUpgradeFeature>(new UpgradeFeature(upgrade));
        }
        return next(context);
    }

    private sealed class UpgradeFeature(IHttpUpgradeFeature inner) : IHttpUpgradeFeature
    {
        public bool IsUpgradableRequest => inner.IsUpgradableRequest;

        public async Task<Stream> UpgradeAsync() => new InvalidUtf8CloseReasonStream(await inner.UpgradeAsync().ConfigureAwait(false));
    }
}

/// <summary>改写服务端发出的「1007、无原因」关闭帧（FIN + Close 操作码、载荷长度 2、状态码 0x03EF；服务端帧不加掩码，ManagedWebSocket 一次写出整帧）。</summary>
internal sealed class InvalidUtf8CloseReasonStream(Stream inner) : Stream
{
    internal const string Reason =
        "A WebSocket text frame was received that could not be decoded to UTF-8 because it contained invalid byte sequences";

    private static readonly byte[] EmptyInvalidPayloadClose = [0x88, 0x02, 0x03, 0xEF];

    private static readonly byte[] ReasonClose = BuildReasonClose();

    private static byte[] BuildReasonClose()
    {
        var reason = global::System.Text.Encoding.UTF8.GetBytes(Reason);
        var frame = new byte[4 + reason.Length];
        frame[0] = 0x88;
        frame[1] = (byte)(2 + reason.Length);
        frame[2] = 0x03;
        frame[3] = 0xEF;
        reason.CopyTo(frame, 4);
        return frame;
    }

    internal static ReadOnlyMemory<byte> Rewrite(ReadOnlyMemory<byte> buffer) =>
        buffer.Span.SequenceEqual(EmptyInvalidPayloadClose) ? ReasonClose : buffer;

    public override bool CanRead => inner.CanRead;

    public override bool CanSeek => false;

    public override bool CanWrite => inner.CanWrite;

    public override long Length => throw new NotSupportedException();

    public override long Position
    {
        get => throw new NotSupportedException();
        set => throw new NotSupportedException();
    }

    public override void Flush() => inner.Flush();

    public override Task FlushAsync(CancellationToken cancellationToken) => inner.FlushAsync(cancellationToken);

    public override int Read(byte[] buffer, int offset, int count) => inner.Read(buffer, offset, count);

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        inner.ReadAsync(buffer, offset, count, cancellationToken);

    public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
        inner.ReadAsync(buffer, cancellationToken);

    public override void Write(byte[] buffer, int offset, int count) => inner.Write(Rewrite(buffer.AsMemory(offset, count)).Span);

    public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        WriteAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

    public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
    {
        var frame = Rewrite(buffer);
        return frame.Equals(buffer) ? inner.WriteAsync(buffer, cancellationToken) : WriteInvalidCloseAsync(cancellationToken);
    }

    private async ValueTask WriteInvalidCloseAsync(CancellationToken cancellationToken)
    {
        // ManagedWebSocket 在这个写操作返回后立即 Abort。Kestrel 的 WriteAsync 只保证进发送队列，
        // 此时中断可能让客户端直接读到 EOF。与会话主动关闭一样，等对端回帧或断开，最长 CloseWait。
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(WebSocketSession.CloseWait);
        await inner.WriteAsync(ReasonClose, timeout.Token).ConfigureAwait(false);
        // 客户端关闭帧最多含 2 字节头、4 字节掩码和 125 字节载荷。
        await inner.ReadAsync(new byte[2 + 4 + 125], timeout.Token).ConfigureAwait(false);
    }

    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

    public override void SetLength(long value) => throw new NotSupportedException();

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            inner.Dispose();
        }
        base.Dispose(disposing);
    }
}
