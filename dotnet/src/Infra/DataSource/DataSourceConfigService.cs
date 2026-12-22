using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.Enums;

namespace Yudao.Module.Infra.DataSource;

/// <summary>解密后的数据源配置。主库没有密码与创建时间。</summary>
internal sealed record DataSourceConfig(long Id, string Name, string Url, string Username, string? Password, DateTime? CreateTime)
{
    /// <summary>便于日志：不含密码。</summary>
    public override string ToString() => $"DataSourceConfig{{id={Id}, name={Name}}}";
}

/// <summary>
/// 数据源配置，对应 Java DataSourceConfigServiceImpl。infra_data_source_config 是 @TenantIgnore 的表；编号 0 是本服务连接的
/// 主库，不落库。保存的配置只用于展示与代码生成选择，本服务不会切换到这些数据源。
/// </summary>
public interface IDataSourceConfigService
{
    Task<long> CreateDataSourceConfigAsync(long? operatorId, DataSourceConfigSaveReqVO request);

    Task UpdateDataSourceConfigAsync(long? operatorId, DataSourceConfigSaveReqVO request);

    Task DeleteDataSourceConfigAsync(long? operatorId, long id);

    Task DeleteDataSourceConfigListAsync(long? operatorId, LongList ids);

    Task<DataSourceConfigRespVO?> GetDataSourceConfigAsync(long id);

    Task<List<DataSourceConfigRespVO>> GetDataSourceConfigListAsync();
}

/// <summary>主库：本服务的 YUDAO_DATABASE_URL 转成的 JDBC 形式，不是 mysql:// 或解析失败时为 null（列表不含主库）。</summary>
internal sealed record MasterDataSource(DataSourceConfig? Config)
{
    /// <summary>编号 0（DataSourceConfigDO.ID_MASTER）。</summary>
    public const long IdMaster = 0;

    /// <summary>主库名（spring.datasource.dynamic.primary 的默认值）。</summary>
    private const string MasterName = "master";

    /// <summary>主库展示时保留的连接参数（不含证书、密钥路径等），其余参数与密码不展示。</summary>
    private static readonly string[] MasterParams = ["ssl-mode", "sslmode", "charset", "collation", "timezone", "application_name"];

    /// <summary>
    /// <c>mysql://用户:密码@主机:端口/库名?参数</c> 转成 <c>jdbc:mysql://主机:端口/库名[?白名单参数]</c> 与用户名，
    /// <c>postgres://</c>、<c>postgresql://</c> 转成 <c>jdbc:postgresql://…</c>（与 Go masterConfig 相同），
    /// <c>sqlserver://</c> 转成 <c>jdbc:sqlserver://主机:端口;databaseName=库名[;encrypt=…][;trustServerCertificate=…]</c>。
    /// Java 展示 spring.datasource.dynamic 主库的原始 JDBC 地址与用户名。
    /// </summary>
    public static MasterDataSource FromDatabaseUrl(string raw)
    {
        if (!Uri.TryCreate(raw, UriKind.Absolute, out var uri) || uri.Authority.Length == 0)
        {
            return new MasterDataSource((DataSourceConfig?)null);
        }
        var username = Uri.UnescapeDataString(uri.UserInfo.Split(':', 2)[0]);
        var query = QueryParams(uri.Query.TrimStart('?'));
        if (uri.Scheme == "sqlserver")
        {
            var url = "jdbc:sqlserver://" + uri.Authority + ";databaseName=" + Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/'))
                + string.Concat(query.Where(pair => pair.Name is "encrypt" or "trustServerCertificate").Select(pair => ";" + pair.Name + "=" + pair.Value));
            return new MasterDataSource(new DataSourceConfig(IdMaster, MasterName, url, username, null, null));
        }
        var kind = uri.Scheme switch
        {
            "mysql" => "mysql",
            "postgres" or "postgresql" => "postgresql",
            _ => null,
        };
        if (kind is null)
        {
            return new MasterDataSource((DataSourceConfig?)null);
        }
        var jdbc = "jdbc:" + kind + "://" + uri.Authority + uri.AbsolutePath;
        var kept = new List<string>();
        foreach (var key in MasterParams)
        {
            foreach (var (name, value) in query)
            {
                if (name == key)
                {
                    kept.Add(key + "=" + Uri.EscapeDataString(value).Replace("%20", "+", StringComparison.Ordinal));
                }
            }
        }
        if (kept.Count > 0)
        {
            jdbc += "?" + string.Join('&', kept);
        }
        return new MasterDataSource(new DataSourceConfig(IdMaster, MasterName, jdbc, username, null, null));
    }

    private static List<(string Name, string Value)> QueryParams(string query)
    {
        var result = new List<(string, string)>();
        foreach (var pair in query.Split('&', StringSplitOptions.RemoveEmptyEntries))
        {
            var eq = pair.IndexOf('=', StringComparison.Ordinal);
            string Decode(string text) => Uri.UnescapeDataString(text.Replace('+', ' '));
            result.Add(eq < 0 ? (Decode(pair), "") : (Decode(pair[..eq]), Decode(pair[(eq + 1)..])));
        }
        return result;
    }
}

internal sealed class DataSourceConfigService(DbFactory dbFactory, AppClock clock, FieldEncryptor encryptor, MasterDataSource master)
    : IDataSourceConfigService
{
    /// <summary>
    /// DataSourceConfigServiceImpl#createDataSourceConfig：先校验能连上再插入。请求里带 id 时照写（BeanUtils.toBean 同名映射，
    /// 自增主键非 null 时写入该列），为 null 或 0 时自增。
    /// </summary>
    public async Task<long> CreateDataSourceConfigAsync(long? operatorId, DataSourceConfigSaveReqVO request)
    {
        await ValidateConnectionOkAsync(request).ConfigureAwait(false);
        var row = new DataSourceConfigDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Url = request.Url!,
            Username = request.Username!,
            Password = encryptor.EncryptBase64(request.Password!),
        };
        return await dbFactory.Create().InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    /// <summary>
    /// DataSourceConfigServiceImpl#updateDataSourceConfig：先校验存在（id 为 null 时同样不存在），再校验能连上；四个字段都非 null，
    /// 全部写入。
    /// </summary>
    public async Task UpdateDataSourceConfigAsync(long? operatorId, DataSourceConfigSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateDataSourceConfigExistsAsync(db, request.Id).ConfigureAwait(false);
        await ValidateConnectionOkAsync(request).ConfigureAwait(false);
        var id = request.Id!.Value;
        var name = request.Name!;
        var url = request.Url!;
        var username = request.Username!;
        var password = encryptor.EncryptBase64(request.Password!);
        await db.UpdateableNoTenant<DataSourceConfigDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Url == url)
            .SetColumns(it => it.Username == username)
            .SetColumns(it => it.Password == password)
            .UpdateFill(clock.Now(), operatorId)
            .Where(it => it.Id == id)
            .ExecuteCommandAsync().ConfigureAwait(false);
    }

    /// <summary>DataSourceConfigServiceImpl#deleteDataSourceConfig（deleteById 同时写 updater、update_time）。</summary>
    public async Task DeleteDataSourceConfigAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateDataSourceConfigExistsAsync(db, id).ConfigureAwait(false);
        await db.UpdateableNoTenant<DataSourceConfigDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId)
            .ConfigureAwait(false);
    }

    /// <summary>DataSourceConfigServiceImpl#deleteDataSourceConfigList：直接 deleteByIds，不存在的编号与 null 成员匹配不到行，空集合不执行。</summary>
    public async Task DeleteDataSourceConfigListAsync(long? operatorId, LongList ids)
    {
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        await dbFactory.Create().UpdateableNoTenant<DataSourceConfigDO>().Where(it => list.Contains(it.Id))
            .MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    /// <summary>DataSourceConfigServiceImpl#getDataSourceConfig：编号 0 为主库，其余从库里读（不存在为 null）。</summary>
    public async Task<DataSourceConfigRespVO?> GetDataSourceConfigAsync(long id) =>
        await GetDataSourceConfigInternalAsync(id).ConfigureAwait(false) is { } config ? DataSourceConfigRespVO.Of(config) : null;

    internal async Task<DataSourceConfig?> GetDataSourceConfigInternalAsync(long id)
    {
        if (id == MasterDataSource.IdMaster)
        {
            return master.Config;
        }
        return await SelectByIdAsync(dbFactory.Create(), id).ConfigureAwait(false);
    }

    /// <summary>DataSourceConfigServiceImpl#getDataSourceConfigList：主库在前，其余按编号顺序。</summary>
    public async Task<List<DataSourceConfigRespVO>> GetDataSourceConfigListAsync()
    {
        var rows = await dbFactory.Create().QueryableNoTenant<DataSourceConfigDO>().OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        var result = new List<DataSourceConfigRespVO>(rows.Count + 1);
        if (master.Config is { } masterConfig)
        {
            result.Add(DataSourceConfigRespVO.Of(masterConfig));
        }
        result.AddRange(rows.Select(row => DataSourceConfigRespVO.Of(Decrypt(row))));
        return result;
    }

    /// <summary>EncryptTypeHandler#getNullableResult：读到的密码解密，NULL 仍为 null；密文不合法时抛异常（系统异常）。</summary>
    private DataSourceConfig Decrypt(DataSourceConfigDO row) =>
        new(row.Id, row.Name, row.Url, row.Username, row.Password is { } password ? encryptor.DecryptStr(password) : null, row.CreateTime);

    private async Task<DataSourceConfig?> SelectByIdAsync(ISqlSugarClient db, long id)
    {
        var rows = await db.QueryableNoTenant<DataSourceConfigDO>().Where(it => it.Id == id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : Decrypt(rows[0]);
    }

    private async Task ValidateDataSourceConfigExistsAsync(ISqlSugarClient db, long? id)
    {
        if (id is not { } value || await SelectByIdAsync(db, value).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.DataSourceConfigNotExists);
        }
    }

    private static async Task ValidateConnectionOkAsync(DataSourceConfigSaveReqVO request)
    {
        if (!await JdbcConnections.IsConnectionOkAsync(request.Url!, request.Username!, request.Password!).ConfigureAwait(false))
        {
            throw ServiceException.Of(ErrorCodeConstants.DataSourceConfigNotOk);
        }
    }
}
