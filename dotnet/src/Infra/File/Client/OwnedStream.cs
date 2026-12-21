namespace Yudao.Module.Infra.File.Client;

/// <summary>
/// 只读的转发流：关闭时先关闭内部流，再释放它依赖的连接（S3 的响应、FTP 的控制连接、SFTP 的会话）。下载接口读完或中止时关闭流，
/// 连接随之释放，对应 Java 各客户端 <c>getStream</c> 返回的 <c>FilterInputStream#close</c>。
/// </summary>
internal sealed class OwnedStream(Stream inner, params IDisposable[] owners) : Stream
{
    private bool _disposed;

    public override bool CanRead => !_disposed && inner.CanRead;

    public override bool CanSeek => false;

    public override bool CanWrite => false;

    public override long Length => throw new NotSupportedException();

    public override long Position
    {
        get => throw new NotSupportedException();
        set => throw new NotSupportedException();
    }

    public override int Read(byte[] buffer, int offset, int count) => inner.Read(buffer, offset, count);

    public override int Read(Span<byte> buffer) => inner.Read(buffer);

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        inner.ReadAsync(buffer, offset, count, cancellationToken);

    public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
        inner.ReadAsync(buffer, cancellationToken);

    public override void Flush()
    {
    }

    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

    public override void SetLength(long value) => throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    protected override void Dispose(bool disposing)
    {
        if (disposing && !_disposed)
        {
            _disposed = true;
            try
            {
                inner.Dispose();
            }
            finally
            {
                foreach (var owner in owners)
                {
                    owner.Dispose();
                }
            }
        }
        base.Dispose(disposing);
    }

    public override async ValueTask DisposeAsync()
    {
        if (!_disposed)
        {
            _disposed = true;
            try
            {
                await inner.DisposeAsync().ConfigureAwait(false);
            }
            finally
            {
                foreach (var owner in owners)
                {
                    if (owner is IAsyncDisposable asyncOwner)
                    {
                        await asyncOwner.DisposeAsync().ConfigureAwait(false);
                    }
                    else
                    {
                        owner.Dispose();
                    }
                }
            }
        }
        await base.DisposeAsync().ConfigureAwait(false);
    }
}
