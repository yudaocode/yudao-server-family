using Renci.SshNet;

namespace Yudao.Module.Infra.File.Client;

/// <summary>
/// SftpFileClient（hutool <c>Sftp</c>、JSch）：文件写在 <c>basePath/path</c>，远程路径固定用 <c>/</c>，库是 SSH.NET。
/// <list type="bullet">
/// <item>每次操作新建一条 SSH 连接与 SFTP 子系统（连接、认证、操作、断开），不复用，理由同 <see cref="FtpFileClient"/>。连接 3 秒、每次读写
/// 10 秒。</item>
/// <item>密码认证，另答键盘交互的提问（所有提问都回答密码，JSch 的 <c>UserInfo</c> 同样处理）；不校验服务器的主机密钥（不订阅
/// <c>HostKeyReceived</c> 即信任任意主机密钥），与 Java 一致（hutool 的 <c>JschUtil</c> 把 <c>StrictHostKeyChecking</c> 设为 <c>no</c>），中间人可以
/// 冒充服务器。</item>
/// <item>上传先按 hutool <c>mkDirs</c> 创建父目录（SSH.NET 没有递归建目录，逐级检查并创建），再写入，同名文件截断后覆盖。</item>
/// <item>下载与删除时文件不存在或是目录抛异常（JSch 的 <c>get</c>、<c>rm</c> 抛 SftpException，Java 不返回 null），下载接口与删除按系统异常。</item>
/// </list>
/// </summary>
internal sealed class SftpFileClient : IFileClient
{
    /// <summary>SftpFileClient#CONNECTION_TIMEOUT：连接超时。</summary>
    internal static readonly TimeSpan ConnectionTimeout = TimeSpan.FromMilliseconds(3000);

    /// <summary>SftpFileClient#SO_TIMEOUT：读写超时。</summary>
    internal static readonly TimeSpan SoTimeout = TimeSpan.FromMilliseconds(10000);

    private readonly long _configId;
    private readonly string? _basePath;
    private readonly string? _domain;
    private readonly string _host;
    private readonly int _port;
    private readonly string _username;
    private readonly string _password;

    public SftpFileClient(long configId, FileClientConfig config)
    {
        _configId = configId;
        _basePath = config.Str("basePath");
        _domain = config.Str("domain");
        _host = config.Str("host") ?? throw new InvalidOperationException("SFTP 配置缺少 host");
        _port = config["port"] is int port ? port : throw new InvalidOperationException("SFTP 配置缺少 port");
        _username = config.Str("username") ?? throw new InvalidOperationException("SFTP 配置缺少 username");
        _password = config.Str("password") ?? throw new InvalidOperationException("SFTP 配置缺少 password");
    }

    public long Id => _configId;

    private async Task<SftpClient> ConnectAsync(CancellationToken cancellationToken)
    {
        var interactive = new KeyboardInteractiveAuthenticationMethod(_username);
        interactive.AuthenticationPrompt += (_, e) =>
        {
            foreach (var prompt in e.Prompts)
            {
                prompt.Response = _password;
            }
        };
        var info = new ConnectionInfo(_host, _port, _username, new PasswordAuthenticationMethod(_username, _password), interactive)
        {
            Timeout = ConnectionTimeout,
        };
        var client = new SftpClient(info) { OperationTimeout = SoTimeout };
        try
        {
            await client.ConnectAsync(cancellationToken).ConfigureAwait(false);
            return client;
        }
        catch
        {
            client.Dispose();
            throw;
        }
    }

    /// <summary>
    /// hutool <c>Sftp#mkDirs</c>：绝对路径从根目录开始，相对路径从登录目录开始，逐级进入，不存在则创建（创建失败不单独报错，以随后写入
    /// 能否成功为准）。用绝对路径检查与创建，不依赖当前目录。
    /// </summary>
    private static async Task MakeDirectoriesAsync(SftpClient client, string dir, CancellationToken cancellationToken)
    {
        var parts = RemotePaths.SplitDirs(dir);
        var current = parts.Length > 0 && parts[0].Length == 0 ? "" : client.WorkingDirectory.TrimEnd('/');
        foreach (var part in parts)
        {
            if (part.Length == 0)
            {
                continue;
            }
            current = current + "/" + part;
            if (await client.ExistsAsync(current, cancellationToken).ConfigureAwait(false))
            {
                continue;
            }
            try
            {
                await client.CreateDirectoryAsync(current, cancellationToken).ConfigureAwait(false);
            }
            catch (Renci.SshNet.Common.SshException)
            {
                // 创建失败（例如并发上传已经建好）不单独报错，以随后写入能否成功为准
            }
        }
    }

    /// <summary>SftpFileClient#upload：先创建父目录，再写入，同名文件截断后覆盖。</summary>
    public async Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken)
    {
        var (filePath, dir, _) = RemotePaths.Split(_basePath, path);
        using var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        await MakeDirectoriesAsync(client, dir, cancellationToken).ConfigureAwait(false);
        await client.UploadFileAsync(content, filePath, true, null, cancellationToken).ConfigureAwait(false);
        return FileClientUrls.FormatFileUrl(_domain, _configId, path);
    }

    /// <summary>
    /// SftpFileClient#delete（hutool <c>Sftp#delFile</c> 即 <c>ChannelSftp#rm</c>）：文件不存在或是目录时 Java 抛异常，这里同样抛出，
    /// 记录保留。
    /// </summary>
    public async Task DeleteAsync(string path, CancellationToken cancellationToken)
    {
        var (filePath, _, _) = RemotePaths.Split(_basePath, path);
        using var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        await EnsureRegularFileAsync(client, filePath, cancellationToken).ConfigureAwait(false);
        await client.DeleteFileAsync(filePath, cancellationToken).ConfigureAwait(false);
    }

    /// <summary>
    /// SftpFileClient#getStream：文件不存在或是目录时 JSch 的 <c>get</c> 抛 SftpException（Java 包成 JschRuntimeException，不返回 null），
    /// 所以这里同样抛出，下载接口按系统异常处理，不是 404。读完（或提前关闭）流时断开连接。
    /// </summary>
    public async Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken)
    {
        var (filePath, _, _) = RemotePaths.Split(_basePath, path);
        var client = await ConnectAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            await EnsureRegularFileAsync(client, filePath, cancellationToken).ConfigureAwait(false);
            var stream = await client.OpenAsync(filePath, FileMode.Open, FileAccess.Read, cancellationToken).ConfigureAwait(false);
            return new OwnedStream(stream, client);
        }
        catch
        {
            client.Dispose();
            throw;
        }
    }

    /// <summary>路径不存在时由 SSH.NET 抛 <c>SftpPathNotFoundException</c>；是目录时抛 <see cref="InvalidOperationException"/>（固定文案，不带路径）。</summary>
    private static async Task EnsureRegularFileAsync(SftpClient client, string filePath, CancellationToken cancellationToken)
    {
        var attributes = await client.GetAttributesAsync(filePath, cancellationToken).ConfigureAwait(false);
        if (attributes.IsDirectory)
        {
            throw new InvalidOperationException("SFTP 路径是目录，不是文件");
        }
    }
}
