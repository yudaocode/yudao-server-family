using System.Buffers;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// multipart 里带 <c>filename</c> 参数的部件（Tomcat 认定的文件部件）。内容不超过 <see cref="SpillThreshold"/> 时留在内存，超过时写入
/// 临时文件（仅当前用户可读写）；请求结束时由所属的 <see cref="MultipartForm"/> 释放，删除临时文件。
/// </summary>
public sealed class MultipartFile : IDisposable
{
    /// <summary>Spring 里文件部件的实际类型，用在参数类型错误的文案里。</summary>
    public const string SpringType = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile";

    /// <summary>超过这个字节数时内容写入临时文件。</summary>
    internal const int SpillThreshold = 256 * 1024;

    private const int BufferSize = 81920;

    private byte[]? _memory;
    private string? _path;

    internal MultipartFile(string field, string? fileName)
    {
        Field = field;
        FileName = fileName;
    }

    /// <summary>表单字段名（Content-Disposition 的 name，已 trim）。</summary>
    public string Field { get; }

    /// <summary>
    /// Spring MultipartFile#getOriginalFilename：按 Spring ContentDisposition#parse 取的 filename，不是 Tomcat 的 filename 参数。
    /// 为 null 时 Spring 把这个部件当参数，不是 MultipartFile（见 <see cref="MultipartForm.GetFile"/>）。
    /// </summary>
    public string? FileName { get; }

    /// <summary>内容的字节数（MultipartFile#getSize）。</summary>
    public long Length { get; private set; }

    /// <summary>临时文件的路径；内容在内存里时为 null（测试用）。</summary>
    internal string? TempPath => _path;

    /// <summary>
    /// 打开内容的只读流，调用方负责关闭。
    /// </summary>
    public Stream OpenRead() =>
        _path is null
            ? new MemoryStream(_memory ?? [], writable: false)
            : new FileStream(_path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete, BufferSize,
                FileOptions.Asynchronous | FileOptions.SequentialScan);

    /// <summary>
    /// 读入内容，超过 <paramref name="limit"/> 字节时返回 false（部件超限）。已写的临时文件由 <see cref="Dispose"/> 删除。
    /// </summary>
    internal async Task<bool> FillAsync(Stream source, long limit, CancellationToken cancellationToken)
    {
        var buffer = ArrayPool<byte>.Shared.Rent(BufferSize);
        using var memory = new MemoryStream();
        FileStream? disk = null;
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
                if (disk is null && total > SpillThreshold)
                {
                    _path = Path.Combine(Path.GetTempPath(), "yudao-multipart-" + Guid.NewGuid().ToString("N"));
                    var options = new FileStreamOptions
                    {
                        Mode = FileMode.CreateNew,
                        Access = FileAccess.Write,
                        Share = FileShare.None,
                        Options = FileOptions.Asynchronous,
                        BufferSize = BufferSize,
                    };
                    if (!OperatingSystem.IsWindows())
                    {
                        options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
                    }
                    disk = new FileStream(_path, options);
                    await disk.WriteAsync(memory.GetBuffer().AsMemory(0, (int)memory.Length), cancellationToken).ConfigureAwait(false);
                    memory.SetLength(0);
                }
                if (disk is null)
                {
                    await memory.WriteAsync(buffer.AsMemory(0, read), cancellationToken).ConfigureAwait(false);
                }
                else
                {
                    await disk.WriteAsync(buffer.AsMemory(0, read), cancellationToken).ConfigureAwait(false);
                }
            }
            Length = total;
            if (disk is null)
            {
                _memory = memory.ToArray();
            }
            return true;
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
            if (disk is not null)
            {
                await disk.DisposeAsync().ConfigureAwait(false);
            }
        }
    }

    /// <summary>删除临时文件。</summary>
    public void Dispose()
    {
        _memory = null;
        if (_path is not null)
        {
            try
            {
                File.Delete(_path);
            }
            catch (IOException)
            {
                // 临时文件删除失败不影响请求结果
            }
            catch (UnauthorizedAccessException)
            {
            }
        }
    }
}
