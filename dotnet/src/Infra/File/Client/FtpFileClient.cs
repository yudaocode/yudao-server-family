using System.Text.RegularExpressions;
using FluentFTP;
using FluentFTP.Exceptions;

namespace Yudao.Module.Infra.File.Client;

/// <summary>
/// FTP、SFTP 共用的远程路径推导（纯函数）：<c>FtpFileClient#getFilePath</c>（<c>basePath + "/" + path</c>，远程路径固定用 <c>/</c>）、
/// <c>StrUtil.removeSuffix(filePath, fileName)</c> 取目录（以 <c>/</c> 结尾）与 hutool <c>mkDirs</c> 的目录切分。
/// </summary>
internal static partial class RemotePaths
{
    /// <summary>
    /// 远程文件的完整路径、所在目录（以 <c>/</c> 结尾）与文件名。basePath 为 null 时 Java 的字符串拼接得到 <c>null</c>。
    /// </summary>
    public static (string FilePath, string Dir, string Name) Split(string? basePath, string path)
    {
        var filePath = (basePath ?? "null") + "/" + path;
        var name = FilePaths.GetName(filePath);
        var dir = filePath.EndsWith(name, StringComparison.Ordinal) ? filePath[..^name.Length] : filePath;
        return (filePath, dir, name);
    }

    /// <summary>
    /// 模拟 Java <c>StrUtil.trim(dir).split("[\\\\/]+")</c>：结尾的空串被去掉，开头的空串（绝对路径）保留；没有分隔符时原样返回
    /// 整个串（不去掉空串）。
    /// </summary>
    public static string[] SplitDirs(string dir)
    {
        var parts = DirSeparators().Split(dir.Trim());
        if (parts.Length == 1)
        {
            return parts;
        }
        var length = parts.Length;
        while (length > 0 && parts[length - 1].Length == 0)
        {
            length--;
        }
        return parts[..length];
    }

    [GeneratedRegex("[\\\\/]+")]
    private static partial Regex DirSeparators();
}

/// <summary>FTP 应答码与异常的归类（对应 Java 的 <c>FTPReply.FILE_UNAVAILABLE</c> 判断）。</summary>
internal static class FtpErrors
{
    /// <summary>FTPReply.FILE_UNAVAILABLE：文件或目录不存在、不可用。</summary>
    public const string FileUnavailable = "550";

    /// <summary>应答码 550：目录、文件不存在或不可用。</summary>
    public static bool IsFileUnavailable(Exception exception) =>
        exception is FtpMissingObjectException
        || (exception is FtpCommandException command && command.CompletionCode == FileUnavailable);
}

/// <summary>
/// FtpFileClient（hutool <c>Ftp</c>、commons-net）：文件写在 <c>basePath/path</c>，库是 FluentFTP。
/// <list type="bullet">
/// <item>每次操作新建一条连接（连接、登录、操作、断开），不复用：控制连接一次只能处理一条命令，Java 的共享连接要靠 synchronized 与
/// reconnectIfTimeout，这里每次请求本来就按配置新建客户端，没有可共享的长期对象。连接 3 秒、每次读写 10 秒（<c>CONNECTION_TIMEOUT</c>、
/// <c>SO_TIMEOUT</c>）。</item>
/// <item><c>mode</c> 按 hutool <c>FtpMode.valueOf</c> 只认 <c>Active</c>、<c>Passive</c>（区分大小写），其它值构造时抛异常；
/// Passive 用 PASV（commons-net 的 <c>enterLocalPassiveMode</c>），Active 用 PORT。</item>
/// <item>上传按 hutool <c>mkDirs</c> 逐级进入目录（不存在则创建，创建失败不单独报错，以随后能否进入为准）再写，同名覆盖；
/// 绝对路径先进入根目录，相对路径按登录目录解析。</item>
/// <item>下载时目录或文件不存在（550）返回 null，下载接口按 404，其它失败抛出；删除时目录进不去抛出，DELE 被服务器拒绝（含文件不存在）
/// 按 hutool <c>deleteFile</c> 只返回 false，不报错。</item>
/// </list>
/// </summary>
internal sealed class FtpFileClient : IFileClient
{
    /// <summary>FtpFileClient#CONNECTION_TIMEOUT：连接超时，毫秒。</summary>
    internal const int ConnectionTimeoutMs = 3000;

    /// <summary>FtpFileClient#SO_TIMEOUT：读写超时，毫秒。</summary>
    internal const int SoTimeoutMs = 10000;

    private readonly long _configId;
    private readonly string? _basePath;
    private readonly string? _domain;
    private readonly string _host;
    private readonly int _port;
    private readonly string _username;
    private readonly string _password;
    private readonly bool _active;

    /// <summary>FtpFileClient#doInit：<c>mode</c> 不是 <c>Active</c>、<c>Passive</c> 时抛 <see cref="InvalidOperationException"/>。</summary>
    public FtpFileClient(long configId, FileClientConfig config)
    {
        _configId = configId;
        _active = ParseMode(config.Str("mode"));
        _basePath = config.Str("basePath");
        _domain = config.Str("domain");
        _host = config.Str("host") ?? throw new InvalidOperationException("FTP 配置缺少 host");
        _port = config["port"] is int port ? port : throw new InvalidOperationException("FTP 配置缺少 port");
        _username = config.Str("username") ?? throw new InvalidOperationException("FTP 配置缺少 username");
        _password = config.Str("password") ?? throw new InvalidOperationException("FTP 配置缺少 password");
    }

    public long Id => _configId;

    /// <summary>hutool <c>FtpMode.valueOf</c>：精确匹配枚举名 <c>Active</c>（true）、<c>Passive</c>（false），其它值报错。</summary>
    internal static bool ParseMode(string? mode) => mode switch
    {
        "Active" => true,
        "Passive" => false,
        _ => throw new InvalidOperationException("No enum constant cn.hutool.extra.ftp.FtpMode." + (mode ?? "null")),
    };

    private async Task<AsyncFtpClient> ConnectAsync(CancellationToken cancellationToken)
    {
        var config = new FtpConfig
        {
            ConnectTimeout = ConnectionTimeoutMs,
            ReadTimeout = SoTimeoutMs,
            DataConnectionConnectTimeout = ConnectionTimeoutMs,
            DataConnectionReadTimeout = SoTimeoutMs,
            DataConnectionType = _active ? FtpDataConnectionType.PORT : FtpDataConnectionType.PASV,
            UploadDataType = FtpDataType.Binary,
            DownloadDataType = FtpDataType.Binary,
            RetryAttempts = 1,
        };
        var client = new AsyncFtpClient(_host, _username, _password, _port, config);
        try
        {
            await client.Connect(cancellationToken).ConfigureAwait(false);
            return client;
        }
        catch
        {
            await client.DisposeAsync().ConfigureAwait(false);
            throw;
        }
    }

    /// <summary>
    /// hutool <c>Ftp#mkDirs</c> 加 <c>cd</c>：绝对路径先进入根目录，逐级进入，进不去就创建后再进入；创建失败（例如并发上传已经建好）
    /// 不单独报错，以随后能否进入为准。结束时当前目录就是 <paramref name="dir"/>。
    /// </summary>
    private static async Task MakeDirectoriesAsync(AsyncFtpClient client, string dir, CancellationToken cancellationToken)
    {
        var parts = RemotePaths.SplitDirs(dir);
        if (parts.Length > 0 && parts[0].Length == 0)
        {
            await client.SetWorkingDirectory("/", cancellationToken).ConfigureAwait(false);
        }
        foreach (var part in parts)
        {
            if (part.Length == 0)
            {
                continue;
            }
            try
            {
                await client.SetWorkingDirectory(part, cancellationToken).ConfigureAwait(false);
                continue;
            }
            catch (FtpException)
            {
                // 进不去：按 hutool 创建后再进入
            }
            try
            {
                await client.CreateDirectory(part, cancellationToken).ConfigureAwait(false);
            }
            catch (FtpException)
            {
                // 创建失败不单独报错，以随后能否进入为准
            }
            await client.SetWorkingDirectory(part, cancellationToken).ConfigureAwait(false);
        }
    }

    /// <summary>FtpFileClient#upload：逐级进入目录（不存在则创建），再按文件名写入，同名文件覆盖。</summary>
    public async Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken)
    {
        var (filePath, dir, name) = RemotePaths.Split(_basePath, path);
        var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        await using (client.ConfigureAwait(false))
        {
            await MakeDirectoriesAsync(client, dir, cancellationToken).ConfigureAwait(false);
            var status = await client.UploadStream(content, name, FtpRemoteExists.Overwrite, createRemoteDir: false, token: cancellationToken)
                .ConfigureAwait(false);
            if (status != FtpStatus.Success)
            {
                throw new FtpException($"上传文件到目标目录 ({filePath}) 失败");
            }
        }
        return FileClientUrls.FormatFileUrl(_domain, _configId, path);
    }

    /// <summary>
    /// FtpFileClient#delete（hutool <c>Ftp#delFile</c>）：进入文件所在目录，进不去时抛出；DELE 被服务器拒绝（含文件不存在）时 hutool 的
    /// <c>deleteFile</c> 只返回 false、不抛异常，所以不报错，只有连接类错误才抛出。
    /// </summary>
    public async Task DeleteAsync(string path, CancellationToken cancellationToken)
    {
        var (_, dir, name) = RemotePaths.Split(_basePath, path);
        var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        await using (client.ConfigureAwait(false))
        {
            await client.SetWorkingDirectory(dir, cancellationToken).ConfigureAwait(false);
            try
            {
                await client.DeleteFile(name, cancellationToken).ConfigureAwait(false);
            }
            catch (FtpCommandException)
            {
                // 服务器拒绝删除（文件不存在、没有权限）：hutool 只返回 false
            }
        }
    }

    /// <summary>
    /// FtpFileClient#getStream：目录或文件不存在（应答码 550）返回 null，下载接口按 404；其它失败抛出。读完（或提前关闭）流时结束传输
    /// 并断开连接。
    /// </summary>
    public async Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken)
    {
        var (_, dir, name) = RemotePaths.Split(_basePath, path);
        var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await client.SetWorkingDirectory(dir, cancellationToken).ConfigureAwait(false);
            var stream = await client.OpenRead(name, FtpDataType.Binary, 0, false, cancellationToken).ConfigureAwait(false);
            return new OwnedStream(stream, client);
        }
        catch (Exception exception) when (FtpErrors.IsFileUnavailable(exception))
        {
            await client.DisposeAsync().ConfigureAwait(false);
            return null;
        }
        catch
        {
            await client.DisposeAsync().ConfigureAwait(false);
            throw;
        }
    }
}
