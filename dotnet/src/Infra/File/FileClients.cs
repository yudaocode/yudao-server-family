using System.Globalization;
using System.Security.Cryptography;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.File;

/// <summary>
/// 文件存储器，对应 Java FileClient。首版只有 DB 与 LOCAL 的实现；S3、FTP、SFTP 的配置可以管理，读写按系统异常
/// （<see cref="UnsupportedFileClient"/>，dotnet/AGENTS.md 第 13 节）。
/// </summary>
internal interface IFileClient
{
    /// <summary>配置编号（FileClient#getId）。</summary>
    long Id { get; }

    /// <summary>写入文件，返回访问 URL（FileClient#upload）。</summary>
    Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken);

    /// <summary>删除文件（FileClient#delete）。</summary>
    Task DeleteAsync(string path, CancellationToken cancellationToken);

    /// <summary>打开文件内容，不存在时返回 null（FileClient#getStream）。</summary>
    Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken);

    /// <summary>预签名上传地址（FileClient#presignPutUrl），默认实现抛 UnsupportedOperationException("不支持的操作")。</summary>
    string PresignPutUrl(string path) => throw new NotSupportedException("不支持的操作");

    /// <summary>预签名读取地址（FileClient#presignGetUrl），默认实现同上。</summary>
    string PresignGetUrl(string url, int? expirationSeconds) => throw new NotSupportedException("不支持的操作");
}

/// <summary>AbstractFileClient 的公共部分。</summary>
internal static class FileClientUrls
{
    /// <summary>
    /// AbstractFileClient#formatFileUrl：<c>{domain}/admin-api/infra/file/{配置编号}/get/{按段编码的 path}</c>，由下载接口读取。
    /// </summary>
    public static string FormatFileUrl(string? domain, long configId, string path) =>
        (domain ?? "null") + "/admin-api/infra/file/" + configId.ToString(CultureInfo.InvariantCulture) + "/get/" + FilePaths.EncodeUrlPath(path);
}

/// <summary>
/// DBFileClient：内容存 infra_file_content，同一路径可以有多行（不去重），读取取编号最大的一行。读写可以在调用方的事务里执行，
/// 让内容与文件记录一起提交或回滚。
/// </summary>
internal sealed class DbFileClient(DbFactory dbFactory, AppClock clock, long configId, string? domain) : IFileClient
{
    public long Id => configId;

    public async Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken)
    {
        using var buffer = new MemoryStream();
        await content.CopyToAsync(buffer, cancellationToken).ConfigureAwait(false);
        return await InsertAsync(dbFactory.Create(), buffer.ToArray(), path, operatorId).ConfigureAwait(false);
    }

    /// <summary>插入一行内容，返回访问 URL。</summary>
    public async Task<string> InsertAsync(ISqlSugarClient db, byte[] data, string path, long? operatorId)
    {
        await db.InsertAsync(new FileContentDO { ConfigId = configId, Path = path, Content = data }, clock.Now(), operatorId)
            .ConfigureAwait(false);
        return FileClientUrls.FormatFileUrl(domain, configId, path);
    }

    public Task DeleteAsync(string path, CancellationToken cancellationToken) => DeleteAsync(dbFactory.Create(), path);

    /// <summary>FileContentMapper#deleteByConfigIdAndPath：按条件逻辑删除该路径的所有行（delete(Wrapper) 不补 updater）。</summary>
    public Task DeleteAsync(ISqlSugarClient db, string path) =>
        db.UpdateableNoTenant<FileContentDO>().Where(it => it.ConfigId == configId && it.Path == path).MarkDeletedWithoutFillAsync();

    /// <summary>DBFileClient#getContent：按编号取最后一行的内容。</summary>
    public async Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<FileContentDO>()
            .Where(it => it.ConfigId == configId && it.Path == path)
            .OrderBy(it => it.Id, OrderByType.Desc).Take(1).ToListAsync(cancellationToken).ConfigureAwait(false);
        return rows.Count == 0 ? null : new MemoryStream(rows[0].Content, writable: false);
    }
}

/// <summary>
/// LocalFileClient：文件写在 basePath 下，同一路径直接覆盖。路径先按 FilePathUtils 校验，再按 Java getFilePath 拼到 basePath
/// （相对路径按进程工作目录）下规范化，结果不在 basePath 之内时报「文件路径不正确」。另外检查已存在的各级是否经符号链接走出 basePath
/// （Java 不检查），走出时按系统异常。
/// </summary>
internal sealed class LocalFileClient(long configId, string basePath, string? domain) : IFileClient
{
    public long Id => configId;

    private string BaseDirectory => Path.TrimEndingDirectorySeparator(Path.GetFullPath(basePath));

    /// <summary>LocalFileClient#getFilePath。</summary>
    internal string GetFilePath(string path)
    {
        FilePaths.ValidatePath(path);
        var baseDirectory = BaseDirectory;
        var filePath = Path.GetFullPath(Path.Combine(baseDirectory, path));
        if (!IsUnder(baseDirectory, filePath))
        {
            throw ServiceException.Of(ErrorCodeConstants.FilePathInvalid);
        }
        return filePath;
    }

    private static bool IsUnder(string baseDirectory, string filePath) =>
        filePath == baseDirectory || filePath.StartsWith(baseDirectory + Path.DirectorySeparatorChar, StringComparison.Ordinal);

    /// <summary>
    /// 从 basePath 往下逐级检查已存在的路径：某一级是符号链接且最终目标不在 basePath（按真实路径）之内时拒绝。
    /// </summary>
    private void EnsureNoEscape(string filePath)
    {
        var baseDirectory = BaseDirectory;
        if (!Directory.Exists(baseDirectory))
        {
            return;
        }
        var realBase = RealPath(baseDirectory);
        var current = baseDirectory;
        foreach (var part in Path.GetRelativePath(baseDirectory, filePath).Split(Path.DirectorySeparatorChar))
        {
            current = Path.Combine(current, part);
            FileSystemInfo info = new FileInfo(current);
            if (info.LinkTarget is null)
            {
                if (!info.Exists && !Directory.Exists(current))
                {
                    return;
                }
                continue;
            }
            var target = info.ResolveLinkTarget(returnFinalTarget: true);
            if (target is null || !IsUnder(realBase, RealPath(target.FullName)))
            {
                throw new InvalidOperationException("本地存储的路径经符号链接指向 basePath 之外");
            }
        }
    }

    private static string RealPath(string path)
    {
        var info = new DirectoryInfo(path);
        var target = info.LinkTarget is null ? null : info.ResolveLinkTarget(returnFinalTarget: true);
        return Path.TrimEndingDirectorySeparator(target?.FullName ?? info.FullName);
    }

    /// <summary>
    /// LocalFileClient#upload：自动建父目录，覆盖同名文件。内容先写到同目录的临时文件 <c>.upload.{随机}.tmp</c>，写完再改名替换，
    /// 写入失败时不留半截文件、原有内容不变（Java 直接截断原文件再写）。
    /// </summary>
    public async Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken)
    {
        var filePath = GetFilePath(path);
        EnsureNoEscape(filePath);
        var directory = Path.GetDirectoryName(filePath)!;
        Directory.CreateDirectory(directory);
        EnsureNoEscape(filePath);
        var temp = Path.Combine(directory, ".upload." + Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(8)) + ".tmp");
        try
        {
            var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None, 81920, useAsync: true);
            await using (output.ConfigureAwait(false))
            {
                await content.CopyToAsync(output, cancellationToken).ConfigureAwait(false);
            }
            System.IO.File.Move(temp, filePath, overwrite: true);
        }
        catch
        {
            System.IO.File.Delete(temp);
            throw;
        }
        return FileClientUrls.FormatFileUrl(domain, configId, path);
    }

    /// <summary>hutool FileUtil.del：文件或目录（递归）都删除，不存在时不报错；符号链接只删链接本身。</summary>
    public Task DeleteAsync(string path, CancellationToken cancellationToken)
    {
        var filePath = GetFilePath(path);
        EnsureNoEscape(Path.GetDirectoryName(filePath)!);
        var info = new FileInfo(filePath);
        if (info.LinkTarget is not null || info.Exists)
        {
            info.Delete();
        }
        else if (Directory.Exists(filePath))
        {
            Directory.Delete(filePath, recursive: true);
        }
        return Task.CompletedTask;
    }

    /// <summary>LocalFileClient#getStream：不存在或不是普通文件（如目录）时返回 null。</summary>
    public Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken)
    {
        var filePath = GetFilePath(path);
        EnsureNoEscape(filePath);
        if (!System.IO.File.Exists(filePath))
        {
            return Task.FromResult<Stream?>(null);
        }
        try
        {
            return Task.FromResult<Stream?>(new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete,
                81920, useAsync: true));
        }
        catch (Exception exception) when (exception is FileNotFoundException or DirectoryNotFoundException)
        {
            return Task.FromResult<Stream?>(null);
        }
    }
}

/// <summary>
/// S3、FTP、SFTP：首版只管理配置，读写、预签名与测试上传都按系统异常（未实现，不声明支持）。
/// </summary>
internal sealed class UnsupportedFileClient(long configId, int storage) : IFileClient
{
    public long Id => configId;

    private NotSupportedException Unsupported() => new($"存储器 {storage} 首版未实现文件读写");

    public Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken) =>
        throw Unsupported();

    public Task DeleteAsync(string path, CancellationToken cancellationToken) => throw Unsupported();

    public Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken) => throw Unsupported();
}

/// <summary>按配置构造客户端（FileClientFactoryImpl#createOrUpdateFileClient），不缓存。</summary>
internal sealed class FileClientFactory(DbFactory dbFactory, AppClock clock)
{
    public IFileClient Create(long configId, FileClientConfig config) => config.Storage switch
    {
        InfraEnums.FileStorageDb => new DbFileClient(dbFactory, clock, configId, config.Str("domain")),
        InfraEnums.FileStorageLocal => new LocalFileClient(configId, config.Str("basePath") ?? "", config.Str("domain")),
        _ => new UnsupportedFileClient(configId, config.Storage),
    };
}
