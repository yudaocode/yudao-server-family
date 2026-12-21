using System.Security.Cryptography;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;
using Yudao.Module.Infra.File.Client;
using Yudao.Module.Infra.File.FileType;
using StringUtils = Yudao.Framework.Common.Util.StringUtils;

namespace Yudao.Module.Infra.File;

/// <summary>
/// 文件服务，对应 Java FileServiceImpl。infra_file、infra_file_content 是 @TenantIgnore 的表，所有租户共用。
/// </summary>
public interface IFileService
{
    Task<string> CreateFileAsync(long? operatorId, FileUpload upload, string? directory, CancellationToken cancellationToken);

    Task<FilePresignedUrlRespVO> PresignPutUrlAsync(string name, string? directory);

    Task<long> CreateFileRecordAsync(long? operatorId, FileCreateReqVO request);

    Task<FileRespVO> GetFileAsync(long id);

    Task<PageResult<FileRespVO>> GetFilePageAsync(FilePageReqVO request);

    Task DeleteFileAsync(long? operatorId, long id, CancellationToken cancellationToken);

    Task DeleteFileListAsync(long? operatorId, LongList ids, CancellationToken cancellationToken);

    Task<FileDownload> OpenFileAsync(long configId, string path, CancellationToken cancellationToken);
}

/// <summary>
/// <see cref="IFileService"/> 的实现。DB 存储器的内容与文件记录在同一事务里写入、删除（Java 分开提交）；LOCAL 的磁盘内容与记录跨资源，
/// 没有原子性（dotnet/AGENTS.md 第 13 节）。
/// </summary>
internal sealed class FileService(DbFactory dbFactory, AppClock clock, FileConfigService configs) : IFileService
{
    /// <summary>FileServiceImpl.ALLOWED_FILE_TYPES：允许上传的文件类型（按内容与文件名识别的结果精确匹配）。</summary>
    private static readonly HashSet<string> AllowedFileTypes = new(StringComparer.Ordinal)
    {
        // 图片
        "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp",
        "image/vnd.microsoft.icon", "image/tiff", "image/avif", "image/heic", "image/heif", "image/svg+xml",
        // 文档
        "application/pdf", "text/plain", "text/csv", "text/markdown", "text/html", "application/xhtml+xml",
        "application/xml", "application/json", "application/epub+zip", "message/rfc822", "application/vnd.ms-outlook",
        "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        // 压缩包
        "application/zip", "application/x-rar-compressed", "application/x-7z-compressed", "application/gzip",
        // 音视频
        "audio/mpeg", "audio/vnd.wave", "audio/vorbis", "audio/ogg", "audio/opus", "audio/mp4", "audio/webm",
        "audio/x-aac", "audio/x-flac", "audio/amr", "audio/x-ms-wma",
        "video/mp4", "video/quicktime", "video/x-msvideo", "video/webm", "video/x-ms-wmv", "video/x-flv",
        "application/x-matroska", "video/x-matroska",
    };

    /// <summary>FileServiceImpl.ALLOWED_BINARY_EXTENSIONS：识别为 application/octet-stream 时仍允许的扩展名。</summary>
    private static readonly HashSet<string> AllowedBinaryExtensions = new(StringComparer.Ordinal) { "bin" };

    /// <summary>
    /// FileServiceImpl#createFile(InputStream, ...)：不信任客户端的类型，按内容头部与文件名识别，校验后写入主配置的存储器并登记 infra_file，
    /// 返回访问 URL。原文件名为空时按内容的 SHA-256 命名。
    /// </summary>
    public async Task<string> CreateFileAsync(long? operatorId, FileUpload upload, string? directory, CancellationToken cancellationToken)
    {
        var name = upload.Name;
        FilePaths.ValidateFileName(name);
        if (upload.Size <= 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.FileIsEmpty);
        }
        var content = upload.Content;
        var size = upload.Size;
        if (string.IsNullOrEmpty(name))
        {
            content.Position = 0;
            var hash = await SHA256.HashDataAsync(content, cancellationToken).ConfigureAwait(false);
            name = Convert.ToHexStringLower(hash);
            size = content.Length;
        }
        return await DoCreateFileAsync(operatorId, content, size, name, directory, cancellationToken).ConfigureAwait(false);
    }

    private async Task<string> DoCreateFileAsync(long? operatorId, Stream content, long size, string name, string? directory,
        CancellationToken cancellationToken)
    {
        content.Position = 0;
        var head = await ReadHeadAsync(content, cancellationToken).ConfigureAwait(false);
        if (head.Length == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.FileIsEmpty);
        }
        content.Position = 0;
        var type = FileTypeUtils.GetMimeType(head, name);
        ValidateContentType(type, name);
        name = AppendExtension(name, type);
        var path = GenerateUploadPath(name, directory);
        var client = await configs.GetMasterFileClientAsync().ConfigureAwait(false);
        var row = new FileDO { ConfigId = client.Id, Name = name, Path = path, Type = type, Size = size };
        await SaveFileAsync(client, content, row, operatorId, cancellationToken).ConfigureAwait(false);
        return row.Url;
    }

    /// <summary>读取头部至多 <see cref="FileTypeUtils.DetectLimit"/> 字节（FileTypeUtils#getMineType(InputStream, name)）。</summary>
    internal static async Task<byte[]> ReadHeadAsync(Stream content, CancellationToken cancellationToken)
    {
        var buffer = new byte[FileTypeUtils.DetectLimit];
        var read = 0;
        while (read < buffer.Length)
        {
            var count = await content.ReadAsync(buffer.AsMemory(read), cancellationToken).ConfigureAwait(false);
            if (count == 0)
            {
                break;
            }
            read += count;
        }
        return buffer[..read];
    }

    /// <summary>
    /// 写入内容并登记文件记录（row.Url 取存储器返回的访问 URL）。
    /// <list type="bullet">
    /// <item>DB 存储器：先在事务外读完内容，再在同一事务里插入内容与记录，任一失败都不留下内容行（Java 分两次提交，登记失败时内容行留在库里）；</item>
    /// <item>LOCAL：先把内容发布到存储目录，再登记记录。两者跨资源，没有原子性：登记失败时新内容留在磁盘上（同路径覆盖时旧内容已被替换），
    /// 与 Java 相同。</item>
    /// </list>
    /// </summary>
    private async Task SaveFileAsync(IFileClient client, Stream content, FileDO row, long? operatorId, CancellationToken cancellationToken)
    {
        if (client is DbFileClient store)
        {
            using var buffer = new MemoryStream();
            await content.CopyToAsync(buffer, cancellationToken).ConfigureAwait(false);
            var data = buffer.ToArray();
            await dbFactory.InTransactionAsync(async tx =>
            {
                row.Url = await store.InsertAsync(tx, data, row.Path, operatorId).ConfigureAwait(false);
                return await tx.InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
            }).ConfigureAwait(false);
            return;
        }
        row.Url = await client.UploadAsync(content, row.Path, row.Type!, operatorId, cancellationToken).ConfigureAwait(false);
        await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>
    /// FileServiceImpl#validateContentType：识别出的类型必须允许上传；文件名带扩展名时按扩展名识别的类型也必须允许上传，且图片与 .bin 的
    /// 扩展名类型必须与内容类型一致。
    /// </summary>
    internal static void ValidateContentType(string type, string? name)
    {
        var nameType = FilePaths.ExtName(name).Length > 0 ? ValidateFileType(name) : null;
        if (!IsAllowedFileType(type, name)
            || ((IsImage(nameType) || IsAllowedBinaryFile(nameType, name)) && type != nameType))
        {
            throw ServiceException.Of(ErrorCodeConstants.FileTypeNotAllowed);
        }
    }

    private static bool IsImage(string? type) => type is not null && FileTypeUtils.IsImage(type);

    /// <summary>FileServiceImpl#validateFileType：只按文件名识别类型，必须允许上传。</summary>
    private static string ValidateFileType(string? name)
    {
        var type = FileTypeUtils.GetMimeTypeByName(name);
        if (!IsAllowedFileType(type, name))
        {
            throw ServiceException.Of(ErrorCodeConstants.FileTypeNotAllowed);
        }
        return type;
    }

    private static bool IsAllowedFileType(string type, string? name) => AllowedFileTypes.Contains(type) || IsAllowedBinaryFile(type, name);

    private static bool IsAllowedBinaryFile(string? type, string? name)
    {
        if (type != FileTypeUtils.OctetStream)
        {
            return false;
        }
        var extension = FilePaths.ExtName(name);
        return extension.Length > 0 && AllowedBinaryExtensions.Contains(extension.ToLowerInvariant());
    }

    /// <summary>FileServiceImpl#appendExtension：文件名没有扩展名时，按类型补上 Tika 登记的第一个扩展名（取不到时不补）。</summary>
    internal static string AppendExtension(string name, string type)
    {
        if (FilePaths.ExtName(name).Length > 0)
        {
            return name;
        }
        return FileTypeUtils.GetExtension(type) is { Length: > 0 } extension ? name + extension : name;
    }

    /// <summary>
    /// FileServiceImpl#generateUploadPath：<c>[目录/]yyyyMMdd/文件名</c>（日期按服务时区，Java 按 JVM 默认时区；基线不加时间戳后缀），
    /// 同一天同名上传得到同一路径。
    /// </summary>
    private string GenerateUploadPath(string name, string? directory)
    {
        FilePaths.ValidateFileName(name);
        FilePaths.ValidatePath(name);
        if (!FilePaths.IsDirectoryValid(directory))
        {
            throw ServiceException.Of(ErrorCodeConstants.FilePathInvalid);
        }
        name = clock.Now().ToString("yyyyMMdd", System.Globalization.CultureInfo.InvariantCulture) + "/" + name;
        return string.IsNullOrEmpty(directory) ? name : directory + "/" + name;
    }

    /// <summary>
    /// FileServiceImpl#presignPutUrl：校验路径与文件名类型后取主配置的预签名上传地址（24 小时）与访问地址（S3 公开访问为直链，私有访问为
    /// 24 小时的 GET 预签名地址；预签名只在本地计算，不访问存储）。DB、LOCAL、FTP、SFTP 不支持预签名，抛 NotSupportedException
    /// （Java 的 UnsupportedOperationException），按系统异常。
    /// </summary>
    public async Task<FilePresignedUrlRespVO> PresignPutUrlAsync(string name, string? directory)
    {
        var path = GenerateUploadPath(name, directory);
        ValidateFileType(name);
        var client = await configs.GetMasterFileClientAsync().ConfigureAwait(false);
        var uploadUrl = client.PresignPutUrl(path);
        var visitUrl = client.PresignGetUrl(path, null);
        return new FilePresignedUrlRespVO { ConfigId = client.Id, UploadUrl = uploadUrl, Url = visitUrl, Path = path };
    }

    /// <summary>
    /// FileServiceImpl#createFile(FileCreateReqVO)：前端直传后登记文件。路径与原文件名的类型必须一致且允许上传，类型以服务端识别的为准；
    /// URL 去掉查询串与片段。不校验配置编号与大小。
    /// </summary>
    public async Task<long> CreateFileRecordAsync(long? operatorId, FileCreateReqVO request)
    {
        FilePaths.ValidatePath(request.Path);
        FilePaths.ValidateFileName(request.Name);
        var type = ValidateFileType(request.Name);
        if (type != ValidateFileType(FilePaths.GetName(request.Path!)))
        {
            throw ServiceException.Of(ErrorCodeConstants.FileTypeNotAllowed);
        }
        var url = FilePaths.RemoveUrlQuery(request.Url!);
        var row = new FileDO
        {
            ConfigId = request.ConfigId,
            Name = request.Name,
            Path = request.Path!,
            Url = url,
            Type = type,
            Size = request.Size,
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>FileServiceImpl#getFile：不存在时报「文件不存在」。</summary>
    public async Task<FileRespVO> GetFileAsync(long id) =>
        FileRespVO.Of(await ValidateFileExistsAsync(dbFactory.Create(), id).ConfigureAwait(false));

    /// <summary>FileMapper#selectPage：路径、类型模糊，创建时间区间，编号倒序。</summary>
    public async Task<PageResult<FileRespVO>> GetFilePageAsync(FilePageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<FileDO>()
                .WhereIF(StringUtils.HasText(request.Path), it => it.Path.Contains(request.Path!))
                .WhereIF(StringUtils.HasText(request.Type), it => it.Type!.Contains(request.Type!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(FileRespVO.Of);
    }

    /// <summary>FileServiceImpl#deleteFile：删除存储器里的文件与记录；路径不合法时拒绝，避免误删。</summary>
    public async Task DeleteFileAsync(long? operatorId, long id, CancellationToken cancellationToken)
    {
        var file = await ValidateFileExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
        var clients = await ContentClientsAsync([file]).ConfigureAwait(false);
        await DeleteFilesAsync(operatorId, [file], clients, [id], cancellationToken).ConfigureAwait(false);
    }

    /// <summary>
    /// FileServiceImpl#deleteFileList：先 selectByIds（空集合按系统异常），删除存储器里的文件，再批量逻辑删除；不存在的编号与 null 成员忽略。
    /// 先校验全部文件的路径与存储配置再删除，任一不通过时什么都不删（Java 逐个删到出错为止，已删的存储内容不恢复、记录全部保留）。
    /// </summary>
    public async Task DeleteFileListAsync(long? operatorId, LongList ids, CancellationToken cancellationToken)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("selectByIds 的编号为空，生成的 IN () 语法错误（Java 同样按系统异常）");
        }
        var list = ids.Values.ToList();
        var files = list.Count == 0
            ? []
            : await dbFactory.Create().QueryableNoTenant<FileDO>().Where(it => list.Contains(it.Id)).OrderBy(it => it.Id)
                .ToListAsync(CancellationToken.None).ConfigureAwait(false);
        var clients = await ContentClientsAsync(files).ConfigureAwait(false);
        await DeleteFilesAsync(operatorId, files, clients, list, cancellationToken).ConfigureAwait(false);
    }

    /// <summary>
    /// 按顺序校验每个文件的路径与配置编号，取各自配置的存储器（同一配置只取一次）；错误与 Java 逐个删除时第一个出错的文件相同。
    /// </summary>
    private async Task<Dictionary<long, IFileClient>> ContentClientsAsync(List<FileDO> files)
    {
        var clients = new Dictionary<long, IFileClient>();
        foreach (var file in files)
        {
            FilePaths.ValidatePath(file.Path);
            // 文件记录没有配置编号：Java 以 null 取缓存的客户端时 NPE，按系统异常
            var configId = file.ConfigId ?? throw new InvalidOperationException("文件记录没有配置编号");
            if (!clients.ContainsKey(configId))
            {
                clients[configId] = await configs.GetFileClientAsync(configId).ConfigureAwait(false);
            }
        }
        return clients;
    }

    /// <summary>
    /// 在一个事务里逻辑删除编号为 ids 的记录并删除 files 的存储内容：DB 存储器的内容行同在事务里，一起提交或回滚；其它存储器（LOCAL）的
    /// 内容在库里的部分都成功后、提交前逐个删除，删除失败时库里的改动回滚，已删的磁盘文件不恢复，提交失败时磁盘文件已删而记录保留
    /// （跨资源，没有原子性）。删除的记录按 MyBatis-Plus deleteById 写 updater、update_time。
    /// </summary>
    private async Task DeleteFilesAsync(long? operatorId, List<FileDO> files, Dictionary<long, IFileClient> clients, List<long> ids,
        CancellationToken cancellationToken)
    {
        if (ids.Count == 0)
        {
            return;
        }
        await dbFactory.InTransactionAsync(async tx =>
        {
            await tx.UpdateableNoTenant<FileDO>().Where(it => ids.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
            var external = new List<FileDO>();
            foreach (var file in files)
            {
                if (clients[file.ConfigId!.Value] is DbFileClient store)
                {
                    await store.DeleteAsync(tx, file.Path).ConfigureAwait(false);
                }
                else
                {
                    external.Add(file);
                }
            }
            foreach (var file in external)
            {
                await clients[file.ConfigId!.Value].DeleteAsync(file.Path, cancellationToken).ConfigureAwait(false);
            }
            return true;
        }).ConfigureAwait(false);
    }

    /// <summary>
    /// FileController#getFileContent 的服务部分：FileServiceImpl#getFileStream 校验路径后打开该配置下的文件（不存在时内容为 null）；
    /// 存在时文件名取 FileMapper#selectLatestByConfigIdAndPath（同一路径多条记录取编号最大的）的原文件名，为空时取路径的最后一段。
    /// </summary>
    public async Task<FileDownload> OpenFileAsync(long configId, string path, CancellationToken cancellationToken)
    {
        FilePaths.ValidatePath(path);
        var client = await configs.GetFileClientAsync(configId).ConfigureAwait(false);
        var content = await client.OpenAsync(path, cancellationToken).ConfigureAwait(false);
        if (content is null)
        {
            return new FileDownload(null, "");
        }
        try
        {
            var rows = await dbFactory.Create().QueryableNoTenant<FileDO>().Where(it => it.ConfigId == configId && it.Path == path)
                .OrderBy(it => it.Id, OrderByType.Desc).Take(1).ToListAsync(cancellationToken).ConfigureAwait(false);
            var filename = rows.Count > 0 && !string.IsNullOrEmpty(rows[0].Name) ? rows[0].Name! : FilePaths.GetName(path);
            return new FileDownload(content, filename);
        }
        catch
        {
            await content.DisposeAsync().ConfigureAwait(false);
            throw;
        }
    }

    private static async Task<FileDO> ValidateFileExistsAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<FileDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? throw ServiceException.Of(ErrorCodeConstants.FileNotExists) : rows[0];
    }
}
