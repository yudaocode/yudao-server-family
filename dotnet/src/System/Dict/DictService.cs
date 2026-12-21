using System.Linq.Expressions;
using SqlSugar;
using Yudao.Framework.Common.Enums;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Dict;

/// <summary>
/// 字典类型服务，对应 Java DictTypeServiceImpl。system_dict_type 是 @TenantIgnore 的表（没有 tenant_id 列）。
/// </summary>
public interface IDictTypeService
{
    Task<long> CreateDictTypeAsync(long? operatorId, DictTypeSaveReqVO request);

    Task UpdateDictTypeAsync(long? operatorId, DictTypeSaveReqVO request);

    Task DeleteDictTypeAsync(long id);

    /// <summary>
    /// DictTypeServiceImpl#deleteDictTypeList：先 selectByIds（空集合时生成 <c>IN ()</c>，按系统异常），任一类型还有字典数据时
    /// 报错；再逐个 updateToDelete（null 成员匹配不到行）。
    /// </summary>
    Task DeleteDictTypeListAsync(LongList ids);

    Task<PageResult<DictTypeRespVO>> GetDictTypePageAsync(DictTypePageReqVO request);

    Task<DictTypeRespVO?> GetDictTypeAsync(long id);

    Task<IReadOnlyList<DictTypeSimpleRespVO>> GetSimpleDictTypeListAsync();
}

/// <summary>
/// 字典数据服务，对应 Java DictDataServiceImpl。system_dict_data 是 @TenantIgnore 的表（没有 tenant_id 列）。
/// </summary>
public interface IDictDataService
{
    Task<long> CreateDictDataAsync(long? operatorId, DictDataSaveReqVO request);

    Task UpdateDictDataAsync(long? operatorId, DictDataSaveReqVO request);

    Task DeleteDictDataAsync(long? operatorId, long id);

    /// <summary>DictDataServiceImpl#deleteDictDataList：直接 deleteByIds，null 成员匹配不到行。</summary>
    Task DeleteDictDataListAsync(long? operatorId, LongList ids);

    /// <summary>开启状态的字典数据，按字典类型、sort 稳定排序（DictDataController#getSimpleDictDataList）。</summary>
    Task<IReadOnlyList<DictDataSimpleRespVO>> GetSimpleDictDataListAsync();

    Task<IReadOnlyList<AppDictDataRespVO>> GetDictDataListByTypeAsync(string type);

    Task<PageResult<DictDataRespVO>> GetDictDataPageAsync(DictDataPageReqVO request);

    Task<DictDataRespVO?> GetDictDataAsync(long id);
}

/// <summary>
/// <see cref="IDictTypeService"/> 的实现。
/// </summary>
internal sealed class DictTypeService(DbFactory dbFactory, AppClock clock) : IDictTypeService
{
    /// <summary>LocalDateTimeUtils.EMPTY：创建时写入 deleted_time，避免唯一索引里出现 null。</summary>
    private static readonly DateTime EmptyTime = new(1970, 1, 1, 0, 0, 0, DateTimeKind.Unspecified);

    public async Task<long> CreateDictTypeAsync(long? operatorId, DictTypeSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateDictTypeNameUniqueAsync(db, null, request.Name!).ConfigureAwait(false);
        await ValidateDictTypeUniqueAsync(db, null, request.Type!).ConfigureAwait(false);
        var row = new DictTypeDO
        {
            Id = request.Id ?? 0,
            Name = request.Name!,
            Type = request.Type!,
            Status = request.Status!.Value,
            Remark = request.Remark,
            DeletedTime = EmptyTime,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateDictTypeAsync(long? operatorId, DictTypeSaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is { } existsId)
        {
            _ = await ValidateDictTypeExistsAsync(db, existsId).ConfigureAwait(false);
        }
        await ValidateDictTypeNameUniqueAsync(db, request.Id, request.Name!).ConfigureAwait(false);
        await ValidateDictTypeUniqueAsync(db, request.Id, request.Type!).ConfigureAwait(false);
        if (request.Id is not { } id)
        {
            return;
        }
        var name = request.Name!;
        var type = request.Type!;
        var status = request.Status!.Value;
        var update = db.UpdateableNoTenant<DictTypeDO>()
            .SetColumns(it => it.Name == name)
            .SetColumns(it => it.Type == type)
            .SetColumns(it => it.Status == status);
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task DeleteDictTypeAsync(long id)
    {
        var db = dbFactory.Create();
        var dictType = await ValidateDictTypeExistsAsync(db, id).ConfigureAwait(false);
        if (await DictDataService.SelectCountByDictTypeAsync(db, dictType.Type).ConfigureAwait(false) > 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.DictTypeHasChildren);
        }
        await UpdateToDeleteAsync(db, id, clock.Now()).ConfigureAwait(false);
    }

    public async Task DeleteDictTypeListAsync(LongList ids)
    {
        if (ids.IsEmpty)
        {
            throw new InvalidOperationException("selectByIds 的编号为空，生成的 IN () 语法错误（Java 同样按系统异常）");
        }
        var db = dbFactory.Create();
        var list = ids.Values.ToList();
        var dictTypes = list.Count == 0
            ? []
            : await db.QueryableNoTenant<DictTypeDO>().Where(it => list.Contains(it.Id)).OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        foreach (var dictType in dictTypes)
        {
            if (await DictDataService.SelectCountByDictTypeAsync(db, dictType.Type).ConfigureAwait(false) > 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.DictTypeHasChildren);
            }
        }
        var now = clock.Now();
        foreach (var id in list)
        {
            await UpdateToDeleteAsync(db, id, now).ConfigureAwait(false);
        }
    }

    public async Task<PageResult<DictTypeRespVO>> GetDictTypePageAsync(DictTypePageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<DictTypeDO>()
                .WhereIF(StringUtils.HasText(request.Name), it => it.Name.Contains(request.Name!))
                .WhereIF(StringUtils.HasText(request.Type), it => it.Type.Contains(request.Type!))
                .WhereIF(request.Status is not null, it => it.Status == request.Status)
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.Id, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(DictTypeRespVO.Of);
    }

    public async Task<DictTypeRespVO?> GetDictTypeAsync(long id)
    {
        var row = await SelectFirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : DictTypeRespVO.Of(row);
    }

    public async Task<IReadOnlyList<DictTypeSimpleRespVO>> GetSimpleDictTypeListAsync()
    {
        var rows = await dbFactory.Create().QueryableNoTenant<DictTypeDO>().OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        return rows.Select(DictTypeSimpleRespVO.Of).ToList();
    }

    /// <summary>DictTypeMapper#selectByType（selectOne：多行按系统异常）。</summary>
    internal static Task<DictTypeDO?> SelectByTypeAsync(ISqlSugarClient db, string type) =>
        db.QueryableNoTenant<DictTypeDO>().Where(it => it.Type == type).OrderBy(it => it.Id).SelectOneAsync("字典类型 type");

    /// <summary>
    /// DictTypeMapper#updateToDelete：<c>UPDATE system_dict_type SET deleted = 1, deleted_time = ? WHERE id = ?</c>，
    /// 自写 SQL，不带未删除条件，也不补 update_time、updater。
    /// </summary>
    private static Task<int> UpdateToDeleteAsync(ISqlSugarClient db, long id, DateTime now) =>
        db.Updateable<DictTypeDO>().SetColumns(it => it.Deleted == true).SetColumns(it => it.DeletedTime == now)
            .Where(it => it.Id == id).ExecuteCommandAsync();

    private static async Task<DictTypeDO?> SelectFirstAsync(ISqlSugarClient db, Expression<Func<DictTypeDO, bool>> where)
    {
        var rows = await db.QueryableNoTenant<DictTypeDO>().Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task<DictTypeDO> ValidateDictTypeExistsAsync(ISqlSugarClient db, long id) =>
        await SelectFirstAsync(db, it => it.Id == id).ConfigureAwait(false) ?? throw ServiceException.Of(ErrorCodeConstants.DictTypeNotExists);

    private static async Task ValidateDictTypeNameUniqueAsync(ISqlSugarClient db, long? id, string name)
    {
        // DictTypeMapper#selectByName：selectOne，多行按系统异常
        var dictType = await db.QueryableNoTenant<DictTypeDO>().Where(it => it.Name == name).OrderBy(it => it.Id).SelectOneAsync("字典类型名称")
            .ConfigureAwait(false);
        if (dictType is not null && (id is null || dictType.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.DictTypeNameDuplicate);
        }
    }

    /// <summary>DictTypeServiceImpl#validateDictTypeUnique：类型为空串时跳过。</summary>
    private static async Task ValidateDictTypeUniqueAsync(ISqlSugarClient db, long? id, string type)
    {
        if (type.Length == 0)
        {
            return;
        }
        var dictType = await SelectByTypeAsync(db, type).ConfigureAwait(false);
        if (dictType is not null && (id is null || dictType.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.DictTypeTypeDuplicate);
        }
    }
}

/// <summary>
/// <see cref="IDictDataService"/> 的实现。
/// </summary>
internal sealed class DictDataService(DbFactory dbFactory, AppClock clock) : IDictDataService
{
    public async Task<long> CreateDictDataAsync(long? operatorId, DictDataSaveReqVO request)
    {
        var db = dbFactory.Create();
        await ValidateDictTypeExistsAsync(db, request.DictType!).ConfigureAwait(false);
        await ValidateDictDataValueUniqueAsync(db, null, request.DictType!, request.Value!).ConfigureAwait(false);
        var row = new DictDataDO
        {
            Id = request.Id ?? 0,
            Sort = request.Sort!.Value,
            Label = request.Label!,
            Value = request.Value!,
            DictType = request.DictType!,
            Status = request.Status!.Value,
            ColorType = request.ColorType,
            CssClass = request.CssClass,
            Remark = request.Remark,
        };
        return await db.InsertAsync(row, clock.Now(), operatorId, request.Id).ConfigureAwait(false);
    }

    public async Task UpdateDictDataAsync(long? operatorId, DictDataSaveReqVO request)
    {
        var db = dbFactory.Create();
        if (request.Id is { } existsId)
        {
            await ValidateDictDataExistsAsync(db, existsId).ConfigureAwait(false);
        }
        await ValidateDictTypeExistsAsync(db, request.DictType!).ConfigureAwait(false);
        await ValidateDictDataValueUniqueAsync(db, request.Id, request.DictType!, request.Value!).ConfigureAwait(false);
        if (request.Id is not { } id)
        {
            return;
        }
        var sort = request.Sort!.Value;
        var label = request.Label!;
        var value = request.Value!;
        var dictType = request.DictType!;
        var status = request.Status!.Value;
        // DictDataDO.cssClass 是 updateStrategy = FieldStrategy.ALWAYS：省略或为 null 时也写入，清为 NULL
        var cssClass = request.CssClass;
        var update = db.UpdateableNoTenant<DictDataDO>()
            .SetColumns(it => it.Sort == sort)
            .SetColumns(it => it.Label == label)
            .SetColumns(it => it.Value == value)
            .SetColumns(it => it.DictType == dictType)
            .SetColumns(it => it.Status == status)
            .SetColumns(it => it.CssClass == cssClass);
        if (request.ColorType is { } colorType)
        {
            update = update.SetColumns(it => it.ColorType == colorType);
        }
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        await update.UpdateFill(clock.Now(), operatorId).Where(it => it.Id == id).ExecuteCommandAsync().ConfigureAwait(false);
    }

    public async Task DeleteDictDataAsync(long? operatorId, long id)
    {
        var db = dbFactory.Create();
        await ValidateDictDataExistsAsync(db, id).ConfigureAwait(false);
        await db.UpdateableNoTenant<DictDataDO>().Where(it => it.Id == id).MarkDeletedAsync(clock.Now(), operatorId).ConfigureAwait(false);
    }

    public async Task DeleteDictDataListAsync(long? operatorId, LongList ids)
    {
        if (ids.Values.Count == 0)
        {
            return;
        }
        var list = ids.Values.ToList();
        await dbFactory.Create().UpdateableNoTenant<DictDataDO>().Where(it => list.Contains(it.Id)).MarkDeletedAsync(clock.Now(), operatorId)
            .ConfigureAwait(false);
    }

    public async Task<IReadOnlyList<DictDataSimpleRespVO>> GetSimpleDictDataListAsync() =>
        (await GetEnabledDictDataListAsync(null).ConfigureAwait(false)).Select(DictDataSimpleRespVO.Of).ToList();

    public async Task<IReadOnlyList<AppDictDataRespVO>> GetDictDataListByTypeAsync(string type) =>
        (await GetEnabledDictDataListAsync(type).ConfigureAwait(false))
            .Select(row => new AppDictDataRespVO(row.Id, row.Label, row.Value, row.DictType)).ToList();

    /// <summary>DictDataServiceImpl#getDictDataList：按字典类型（String#compareTo）、sort 稳定排序，空串不加字典类型条件。</summary>
    private async Task<IOrderedEnumerable<DictDataDO>> GetEnabledDictDataListAsync(string? type)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<DictDataDO>().Where(it => it.Status == CommonStatus.Enable)
            .WhereIF(!string.IsNullOrEmpty(type), it => it.DictType == type)
            .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
        return rows.OrderBy(row => row.DictType, StringComparer.Ordinal).ThenBy(row => row.Sort);
    }

    /// <summary>DictDataMapper#selectPage：likeIfPresent(label)、eqIfPresent(dictType、status)，按 dict_type、sort 倒序。</summary>
    public async Task<PageResult<DictDataRespVO>> GetDictDataPageAsync(DictDataPageReqVO request)
    {
        var db = dbFactory.Create();
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<DictDataDO>()
                .WhereIF(StringUtils.HasText(request.Label), it => it.Label.Contains(request.Label!))
                // eqIfPresent 按 ObjectUtil.isNotEmpty：空串不加条件，纯空白照常比较
                .WhereIF(!string.IsNullOrEmpty(request.DictType), it => it.DictType == request.DictType)
                .WhereIF(request.Status is not null, it => it.Status == request.Status),
            request, query => query.OrderBy(it => it.DictType, OrderByType.Desc).OrderBy(it => it.Sort, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(DictDataRespVO.Of);
    }

    public async Task<DictDataRespVO?> GetDictDataAsync(long id)
    {
        var row = await SelectFirstAsync(dbFactory.Create(), it => it.Id == id).ConfigureAwait(false);
        return row is null ? null : DictDataRespVO.Of(row);
    }

    /// <summary>
    /// DictFrameworkUtils#parseDictDataLabel：该类型下值相等的字典数据的标签（不看状态，按 sort 稳定排序后取第一个），找不到时为 null。
    /// db 传调用方正在用的连接（事务里传事务）。
    /// </summary>
    internal static async Task<string?> ParseDictDataLabelAsync(ISqlSugarClient db, string dictType, string value)
    {
        var rows = await db.QueryableNoTenant<DictDataDO>().Where(it => it.DictType == dictType).OrderBy(it => it.Id).ToListAsync()
            .ConfigureAwait(false);
        return rows.OrderBy(row => row.Sort).FirstOrDefault(row => row.Value == value)?.Label;
    }

    /// <summary>DictDataMapper#selectCountByDictType。</summary>
    internal static Task<int> SelectCountByDictTypeAsync(ISqlSugarClient db, string dictType) =>
        db.QueryableNoTenant<DictDataDO>().Where(it => it.DictType == dictType).CountAsync();

    private static async Task<DictDataDO?> SelectFirstAsync(ISqlSugarClient db, Expression<Func<DictDataDO, bool>> where)
    {
        var rows = await db.QueryableNoTenant<DictDataDO>().Where(where).OrderBy(it => it.Id).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    private static async Task ValidateDictDataExistsAsync(ISqlSugarClient db, long id)
    {
        if (await SelectFirstAsync(db, it => it.Id == id).ConfigureAwait(false) is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.DictDataNotExists);
        }
    }

    /// <summary>DictDataServiceImpl#validateDictTypeExists：字典类型存在且开启。</summary>
    private static async Task ValidateDictTypeExistsAsync(ISqlSugarClient db, string type)
    {
        var dictType = await DictTypeService.SelectByTypeAsync(db, type).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.DictTypeNotExists);
        if (dictType.Status != CommonStatus.Enable)
        {
            throw ServiceException.Of(ErrorCodeConstants.DictTypeNotEnable);
        }
    }

    private static async Task ValidateDictDataValueUniqueAsync(ISqlSugarClient db, long? id, string dictType, string value)
    {
        // DictDataMapper#selectByDictTypeAndValue：selectOne，多行按系统异常
        var dictData = await db.QueryableNoTenant<DictDataDO>().Where(it => it.DictType == dictType && it.Value == value)
            .OrderBy(it => it.Id).SelectOneAsync("字典数据 dictType + value").ConfigureAwait(false);
        if (dictData is not null && (id is null || dictData.Id != id))
        {
            throw ServiceException.Of(ErrorCodeConstants.DictDataValueDuplicate);
        }
    }
}

/// <summary>
/// @InDict 用到的字典值列表（DictDataServiceImpl#getDictDataListByDictType：不看状态，按 sort 稳定排序）。参数校验是同步的，这里同步查库；
/// Java DictFrameworkUtils 的 1 分钟本地缓存这里不存在，每次查库。
/// </summary>
internal sealed class DictDataValueSource(DbFactory dbFactory) : Framework.Dict.IDictDataValueSource
{
    public IReadOnlyList<string> GetDictDataValueList(string dictType) =>
        dbFactory.Create().QueryableNoTenant<DictDataDO>().Where(it => it.DictType == dictType).OrderBy(it => it.Id).ToList()
            .OrderBy(row => row.Sort).Select(row => row.Value).ToList();
}

/// <summary>
/// Excel 的字典转换用到的字典数据（DictFrameworkUtils#getDictDataListByDictType：不看状态，按 sort 稳定排序）。
/// Java 的 1 分钟本地缓存这里不存在，由 <see cref="Framework.Excel.DictConverter"/> 在请求内缓存。
/// </summary>
internal sealed class ExcelDictDataSource(DbFactory dbFactory) : Framework.Excel.IDictDataSource
{
    public async Task<IReadOnlyList<Framework.Excel.DictDataItem>> GetDictDataListAsync(
        string dictType, CancellationToken cancellationToken = default)
    {
        var rows = await dbFactory.Create().QueryableNoTenant<DictDataDO>().Where(it => it.DictType == dictType).OrderBy(it => it.Id)
            .ToListAsync(cancellationToken).ConfigureAwait(false);
        return rows.OrderBy(row => row.Sort).Select(row => new Framework.Excel.DictDataItem(row.Value, row.Label)).ToList();
    }
}
