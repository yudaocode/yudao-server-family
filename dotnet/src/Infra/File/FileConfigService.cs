using System.Data;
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

namespace Yudao.Module.Infra.File;

/// <summary>
/// 文件配置服务，对应 Java FileConfigServiceImpl。infra_file_config 是 @TenantIgnore 的表，所有租户共用。
/// Java 用 Guava 本地缓存（10 秒刷新）保存各配置的客户端；这里每次按库里的配置构造客户端，不缓存，改配置、换主配置后立即生效。
/// </summary>
public interface IFileConfigService
{
    Task<long> CreateFileConfigAsync(long? operatorId, FileConfigSaveReqVO request);

    Task UpdateFileConfigAsync(long? operatorId, FileConfigSaveReqVO request);

    Task UpdateFileConfigMasterAsync(long? operatorId, long id);

    Task DeleteFileConfigAsync(long? operatorId, long id);

    Task DeleteFileConfigListAsync(long? operatorId, LongList ids);

    Task<FileConfigRespVO?> GetFileConfigAsync(long id);

    Task<PageResult<FileConfigRespVO>> GetFileConfigPageAsync(FileConfigPageReqVO request);

    Task<string> TestFileConfigAsync(long? operatorId, long id, CancellationToken cancellationToken);
}

/// <summary>
/// <see cref="IFileConfigService"/> 的实现；文件服务另用 <see cref="GetFileClientAsync"/>、<see cref="GetMasterFileClientAsync"/>。
/// </summary>
internal sealed class FileConfigService(DbFactory dbFactory, AppClock clock, FileClientFactory clients) : IFileConfigService
{
    /// <summary>
    /// FileConfigServiceImpl#testFileConfig 上传的测试图片，取自 Java yudao-module-infra/src/main/resources/file/erweima.jpg
    /// （9be291b8，MIT，见同目录 LICENSE-erweima.txt）。
    /// </summary>
    private static readonly Lazy<byte[]> TestImage = new(() =>
    {
        using var stream = typeof(FileConfigService).Assembly.GetManifestResourceStream("Yudao.Module.Infra.File.erweima.jpg")
            ?? throw new InvalidOperationException("缺少内嵌资源 erweima.jpg");
        using var buffer = new MemoryStream();
        stream.CopyTo(buffer);
        return buffer.ToArray();
    });

    /// <summary>
    /// FileConfigServiceImpl#createFileConfig：config 按 storage 的配置类解析并校验，新建的不是主配置。请求里带 id 时照写
    /// （FileConfigConvert 同名映射；主键冲突按系统异常），不带或为 0 时自增。
    /// </summary>
    public async Task<long> CreateFileConfigAsync(long? operatorId, FileConfigSaveReqVO request)
    {
        var config = FileClientConfigs.ParseRequest(request.Storage!.Value, request.Config!.Value);
        var row = new FileConfigDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Storage = request.Storage.Value,
            Remark = request.Remark,
            Master = false,
            Config = config.ToJson(),
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>
    /// FileConfigServiceImpl#updateFileConfig：config 按库里原有的 storage 解析，但请求里的 storage 照样写入（与 Java 一致）；
    /// master 不改，remark 为 null 时不写。
    /// </summary>
    public async Task UpdateFileConfigAsync(long? operatorId, FileConfigSaveReqVO request)
    {
        var db = dbFactory.Create();
        var found = await ValidateFileConfigExistsAsync(db, request.Id).ConfigureAwait(false);
        var config = FileClientConfigs.ParseRequest(found.Storage, request.Config!.Value);
        var id = found.Id;
        var name = request.Name!;
        var storage = request.Storage!.Value;
        var text = config.ToJson();
        var update = db.UpdateableNoTenant<FileConfigDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Storage == storage)
            .SetColumns(it => it.Config == text);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>
    /// 主配置的切换与删除共用的守卫：在事务里按编号顺序锁住全部未删除的配置行（SELECT … FOR UPDATE），三个入口都先拿同一组锁，
    /// 再在锁内判断目标是否存在、是否主配置，彼此串行，始终恰好留一条主配置。Java 在锁外判断（切换主配置时目标被并发删除会让所有配置
    /// 都不是主配置，删除时目标被并发设为主配置会删掉主配置），这里收紧（与 Go 相同，dotnet/AGENTS.md 第 13 节）；校验的顺序与错误码不变。
    /// </summary>
    private static async Task<Dictionary<long, FileConfigDO>> LockConfigsAsync(ISqlSugarClient tx)
    {
        var rows = await tx.QueryableNoTenant<FileConfigDO>().OrderBy(it => it.Id).ToListForUpdateAsync(tx).ConfigureAwait(false);
        return rows.ToDictionary(row => row.Id);
    }

    /// <summary>
    /// FileConfigServiceImpl#updateFileConfigMaster（事务）：先把所有未删除的配置置为非主配置，再把该配置置为主配置。目标在锁内判断存在，
    /// 不存在时整体回滚。
    /// </summary>
    public async Task UpdateFileConfigMasterAsync(long? operatorId, long id)
    {
        await ValidateFileConfigExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
        await dbFactory.InTransactionAsync(async tx =>
        {
            var locked = await LockConfigsAsync(tx).ConfigureAwait(false);
            if (!locked.ContainsKey(id))
            {
                throw ServiceException.Of(ErrorCodeConstants.FileConfigNotExists);
            }
            var now = clock.Now();
            await tx.UpdateableNoTenant<FileConfigDO>().SetColumns(it => it.Master == false).UpdateFill(now, operatorId)
                .ExecuteCommandAsync().ConfigureAwait(false);
            await tx.UpdateableNoTenant<FileConfigDO>().SetColumns(it => it.Master == true).UpdateFill(now, operatorId)
                .Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
            return true;
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
    }

    /// <summary>FileConfigServiceImpl#deleteFileConfig：主配置不允许删除。是否存在、是否主配置在锁内判断。</summary>
    public async Task DeleteFileConfigAsync(long? operatorId, long id)
    {
        await ValidateFileConfigExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
        await dbFactory.InTransactionAsync(async tx =>
        {
            var locked = await LockConfigsAsync(tx).ConfigureAwait(false);
            if (!locked.TryGetValue(id, out var found))
            {
                throw ServiceException.Of(ErrorCodeConstants.FileConfigNotExists);
            }
            if (found.Master)
            {
                throw ServiceException.Of(ErrorCodeConstants.FileConfigDeleteFailMaster);
            }
            await tx.UpdateableNoTenant<FileConfigDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
            return true;
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
    }

    /// <summary>
    /// FileConfigServiceImpl#deleteFileConfigList：先 selectByIds（空集合时生成 <c>IN ()</c>，按系统异常；读出的每行解析 config，失败按
    /// 系统异常），任一为主配置时整体拒绝；不存在的编号与 null 成员忽略。在锁内判断。
    /// </summary>
    public async Task DeleteFileConfigListAsync(long? operatorId, LongList ids)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("selectByIds 的编号为空，生成的 IN () 语法错误（Java 同样按系统异常）");
        }
        var list = ids.Values.ToList();
        await dbFactory.InTransactionAsync(async tx =>
        {
            var locked = await LockConfigsAsync(tx).ConfigureAwait(false);
            var rows = locked.Values.Where(row => list.Contains(row.Id)).OrderBy(row => row.Id).ToList();
            foreach (var row in rows)
            {
                _ = ParseStored(row);
            }
            if (rows.Any(row => row.Master))
            {
                throw ServiceException.Of(ErrorCodeConstants.FileConfigDeleteFailMaster);
            }
            if (list.Count > 0)
            {
                await tx.UpdateableNoTenant<FileConfigDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
                    .ConfigureAwait(false);
            }
            return true;
        }, IsolationLevel.ReadCommitted).ConfigureAwait(false);
    }

    /// <summary>FileConfigMapper#selectById：不存在返回 null；config 无法解析按系统异常（Java 的类型处理器在读出时报错）。</summary>
    public async Task<FileConfigRespVO?> GetFileConfigAsync(long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false);
        return row is null ? null : FileConfigRespVO.Of(row, ParseStored(row));
    }

    /// <summary>FileConfigMapper#selectPage：名称模糊、存储器精确、创建时间区间，编号倒序。</summary>
    public async Task<PageResult<FileConfigRespVO>> GetFileConfigPageAsync(FileConfigPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<FileConfigDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(request.Storage is not null, it => it.Storage == request.Storage)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(row => FileConfigRespVO.Of(row, ParseStored(row)));
    }

    /// <summary>
    /// FileConfigServiceImpl#testFileConfig：用该配置上传一张测试图片到 <c>public/{UUID}.jpg</c>，返回 URL；不写 infra_file、不校验类型
    /// （DB 存储器会写一行 infra_file_content）。
    /// </summary>
    public async Task<string> TestFileConfigAsync(long? operatorId, long id, CancellationToken cancellationToken)
    {
        await ValidateFileConfigExistsAsync(dbFactory.Create(), id).ConfigureAwait(false);
        var client = await GetFileClientAsync(id).ConfigureAwait(false);
        var path = "public/" + Guid.NewGuid().ToString("N") + ".jpg";
        using var content = new MemoryStream(TestImage.Value, writable: false);
        return await client.UploadAsync(content, path, "image/jpeg", operatorId, cancellationToken).ConfigureAwait(false);
    }

    /// <summary>
    /// FileConfigServiceImpl#getFileClient：配置不存在时 Java 的缓存加载得到 null（Guava 抛 InvalidCacheLoadException），按系统异常。
    /// </summary>
    internal async Task<IFileClient> GetFileClientAsync(long id)
    {
        var row = await SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false)
            ?? throw new InvalidOperationException($"文件配置 {id} 不存在，无法取得客户端");
        return ClientOf(row);
    }

    /// <summary>
    /// FileConfigServiceImpl#getMasterFileClient：FileConfigMapper#selectByMaster 是 selectOne，没有主配置或有多个主配置时按系统异常。
    /// </summary>
    internal async Task<IFileClient> GetMasterFileClientAsync()
    {
        var rows = await dbFactory.Create().QueryableNoTenant<FileConfigDO>().Where(it => it.Master == true).OrderBy(it => it.Id).Take(2)
            .ToListAsync().ConfigureAwait(false);
        return rows.Count switch
        {
            0 => throw new InvalidOperationException("没有主文件配置"),
            1 => ClientOf(rows[0]),
            _ => throw new InvalidOperationException("有多个主文件配置"),
        };
    }

    /// <summary>
    /// Java 按库里的 storage 选客户端、按 <c>@class</c> 解析配置，两者不一致时构造客户端失败（系统异常）；配置为空白（读成 null）时
    /// FileClientFactoryImpl 取 config 的属性 NPE，同样按系统异常。
    /// </summary>
    private IFileClient ClientOf(FileConfigDO row)
    {
        var config = ParseStored(row) ?? throw new InvalidOperationException($"文件配置 {row.Id} 的 config 为空，无法构造客户端");
        if (config.Storage != row.Storage)
        {
            throw new InvalidOperationException($"文件配置 {row.Id} 的存储器 {row.Storage} 与配置类型不一致");
        }
        return clients.Create(row.Id, config);
    }

    /// <summary>
    /// FileClientConfigTypeHandler 继承的 AbstractJsonTypeHandler（MyBatis-Plus 3.5.18.1）：<c>StringUtils.isBlank(json) ? null : parse(json)</c>，
    /// 空白按 Character.isWhitespace 判断（含全角空格 U+3000、U+2003 等，不含不换行空格）。
    /// </summary>
    private static FileClientConfig? ParseStored(FileConfigDO row) =>
        row.Config is null || row.Config.All(StringUtils.IsJavaWhitespace) ? null : FileClientConfigs.ParseStored(row.Config);

    private static async Task<FileConfigDO?> SelectByIdAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<FileConfigDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task<FileConfigDO> ValidateFileConfigExistsAsync(ISqlSugarClient db, long? id)
    {
        if (id is not { } value)
        {
            throw ServiceException.Of(ErrorCodeConstants.FileConfigNotExists);
        }
        var row = await SelectByIdAsync(db, value).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.FileConfigNotExists);
        // selectById 读出时由类型处理器解析 config，失败按系统异常
        _ = ParseStored(row);
        return row;
    }
}
