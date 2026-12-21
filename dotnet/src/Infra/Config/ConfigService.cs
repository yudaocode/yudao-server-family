using System.Linq.Expressions;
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

namespace Yudao.Module.Infra.Config;

/// <summary>
/// 参数配置服务，对应 Java ConfigServiceImpl。infra_config 是 @TenantIgnore 的表（没有 tenant_id 列）。
/// </summary>
public interface IConfigService
{
    Task<long> CreateConfigAsync(long? operatorId, ConfigSaveReqVO request);

    Task UpdateConfigAsync(long? operatorId, ConfigSaveReqVO request);

    Task DeleteConfigAsync(long? operatorId, long id);

    /// <summary>
    /// ConfigServiceImpl#deleteConfigList：先 selectByIds（空集合时生成 <c>IN ()</c>，按系统异常），任一为系统内置时报错，
    /// 再 deleteByIds（null 成员匹配不到行）。
    /// </summary>
    Task DeleteConfigListAsync(long? operatorId, LongList ids);

    Task<ConfigRespVO?> GetConfigAsync(long id);

    /// <summary>ConfigController#getConfigKey：不存在返回 null，不可见时报错。</summary>
    Task<string?> GetConfigValueByKeyAsync(string key);

    Task<PageResult<ConfigRespVO>> GetConfigPageAsync(ConfigPageReqVO request);
}

/// <summary>
/// <see cref="IConfigService"/> 的实现。
/// </summary>
internal sealed class ConfigService(DbFactory dbFactory, AppClock clock) : IConfigService
{
    public async Task<long> CreateConfigAsync(long? operatorId, ConfigSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateConfigKeyUniqueAsync(db, null, request.Key!).ConfigureAwait(false);
        // ConfigConvert 同名映射 id：请求带编号时照写（见 TenantQueries.InsertAsync 的说明）
        var row = new ConfigDO
        {
            Id = request.Id ?? 0,
            Category = request.Category!,
            Type = ConfigType.Custom,
            Name = request.Name!,
            ConfigKey = request.Key!,
            Value = request.Value!,
            Visible = request.Visible!.Value,
            Remark = request.Remark,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateConfigAsync(long? operatorId, ConfigSaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is { } existsId)
        {
            _ = await ValidateConfigExistsAsync(db, existsId).ConfigureAwait(false);
        }
        await ValidateConfigKeyUniqueAsync(db, request.Id, request.Key!).ConfigureAwait(false);
        // 没有编号时 Java updateById 生成 WHERE id = null，不更新任何行
        if (request.Id is not { } id)
        {
            return;
        }
        var category = request.Category!;
        var name = request.Name!;
        var key = request.Key!;
        var value = request.Value!;
        var visible = request.Visible!.Value;
        var update = db.UpdateableNoTenant<ConfigDO>()
            .SetColumns(it => it.Category == category)
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.ConfigKey == key)
            .SetColumns(it => it.Value == value)
            .SetColumns(it => it.Visible == visible);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task DeleteConfigAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        var config = await ValidateConfigExistsAsync(db, id).ConfigureAwait(false);
        if (config.Type == ConfigType.System)
        {
            throw ServiceException.Of(ErrorCodeConstants.ConfigCanNotDeleteSystemType);
        }
        await db.UpdateableNoTenant<ConfigDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteConfigListAsync(long? operatorId, LongList ids)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("selectByIds 的编号为空，生成的 IN () 语法错误（Java 同样按系统异常）");
        }
        var list = ids.Values.ToList();
        if (list.Count == 0)
        {
            return;
        }
        var db = dbFactory.Create();
        var configs = await db.QueryableNoTenant<ConfigDO>().Where(it => list.Contains(it.Id)).OrderBy(it => it.Id).ToListAsync()
            .ConfigureAwait(false);
        if (configs.Any(config => config.Type == ConfigType.System))
        {
            throw ServiceException.Of(ErrorCodeConstants.ConfigCanNotDeleteSystemType);
        }
        await db.UpdateableNoTenant<ConfigDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task<ConfigRespVO?> GetConfigAsync(long id)
    {
        var row = await SelectFirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : ConfigRespVO.Of(row);
    }

    public async Task<string?> GetConfigValueByKeyAsync(string key)
    {
        var row = await SelectByKeyAsync(key).ConfigureAwait(false);
        if (row is null)
        {
            return null;
        }
        if (!row.Visible)
        {
            throw ServiceException.Of(ErrorCodeConstants.ConfigGetValueErrorIfVisible);
        }
        return row.Value;
    }

    /// <summary>ConfigApiImpl#getConfigValueByKey（经 <see cref="Api.IConfigApi"/> 给其它模块）：不存在返回 null，不校验是否可见。</summary>
    internal async Task<string?> GetConfigValueForApiAsync(string key) => (await SelectByKeyAsync(key).ConfigureAwait(false))?.Value;

    private async Task<ConfigDO?> SelectByKeyAsync(string key)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<ConfigDO>().Where(it => it.ConfigKey == key).OrderBy(it => it.Id).Take(2)
            .ToListAsync().ConfigureAwait(false);
        if (rows.Count > 1)
        {
            // ConfigMapper#selectByKey 是 selectOne：多于一行时 MyBatis 抛 TooManyResultsException，按系统异常
            throw new InvalidOperationException("参数键名 " + key + " 对应多条参数配置");
        }
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>ConfigMapper#selectPage：likeIfPresent(name、config_key)、eqIfPresent(type)、betweenIfPresent(create_time)，按 id 倒序。</summary>
    public async Task<PageResult<ConfigRespVO>> GetConfigPageAsync(ConfigPageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<ConfigDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(StringUtils.HasText(request.Key), it => it.ConfigKey.Contains(request.Key!))
                .WhereIF(request.Type is not null, it => it.Type == request.Type)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(ConfigRespVO.Of);
    }

    private static async Task<ConfigDO?> SelectFirstAsync(ISqlSugarClient db, Expression<Func<ConfigDO, bool>> where)
    {
        var rows = await db.QueryableNoTenant<ConfigDO>().Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task<ConfigDO> ValidateConfigExistsAsync(ISqlSugarClient db, long id) =>
        await SelectFirstAsync(db, it => it.Id == id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.ConfigNotExists);

    /// <summary>
    /// ConfigServiceImpl#validateConfigKeyUnique：ConfigMapper#selectByKey 是 selectOne，库里已有同键多行时 MyBatis 抛
    /// TooManyResultsException，按系统异常、不写库。
    /// </summary>
    private static async Task ValidateConfigKeyUniqueAsync(ISqlSugarClient db, long? id, string key)
    {
        var rows = await db.QueryableNoTenant<ConfigDO>().Where(it => it.ConfigKey == key).OrderBy(it => it.Id).Take(2).ToListAsync()
            .ConfigureAwait(false);
        if (rows.Count > 1)
        {
            throw new InvalidOperationException("参数键名对应多条参数配置（selectOne 期望一行）");
        }
        if (rows.Count == 1 && (id is null || rows[0].Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.ConfigKeyDuplicate);
        }
    }
}
