using System.Data.Common;
using System.IO.Compression;
using System.Text;
using SqlSugar;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Tenant;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;
using Yudao.Module.Infra.Codegen.Engine;
using Yudao.Module.Infra.Codegen.Meta;
using Yudao.Module.Infra.Dal;
using Yudao.Module.Infra.DataSource;
using Yudao.Module.Infra.Enums;
using DbTableInfo = Yudao.Module.Infra.Codegen.Meta.DbTableInfo;

namespace Yudao.Module.Infra.Codegen;

/// <summary>
/// 代码生成，对应 Java CodegenServiceImpl、DatabaseTableServiceImpl（规则同 Go <c>internal/infra/codegen</c>）。infra_codegen_table、
/// infra_codegen_column 标注 @TenantIgnore，所有租户共用。表结构经数据源配置读取：编号 0 是本服务的主库，其它数据源每次请求新建连接。
/// </summary>
public interface ICodegenService
{
    /// <summary>CodegenServiceImpl#getDatabaseTableList：表名、注释按 String#contains（区分大小写）过滤，再去掉该数据源已导入的表。</summary>
    Task<List<DatabaseTableRespVO>> GetDatabaseTableListAsync(long dataSourceConfigId, string? name, string? comment);

    /// <summary>CodegenServiceImpl#createCodegenList：整个请求一个事务，逐张导入，任一张失败全部回滚。</summary>
    Task<List<long>> CreateCodegenListAsync(long? operatorId, string? author, CodegenCreateListReqVO request);

    Task UpdateCodegenAsync(long? operatorId, CodegenUpdateReqVO request);

    Task SyncCodegenFromDBAsync(long? operatorId, long tableId);

    Task DeleteCodegenAsync(long? operatorId, long tableId);

    Task DeleteCodegenListAsync(long? operatorId, LongList tableIds);

    Task<List<CodegenTableRespVO>> GetCodegenTableListAsync(long dataSourceConfigId);

    Task<PageResult<CodegenTableRespVO>> GetCodegenTablePageAsync(CodegenTablePageReqVO request);

    Task<CodegenDetailRespVO> GetCodegenDetailAsync(long tableId);

    Task<List<CodegenPreviewRespVO>> PreviewCodegenAsync(long tableId);

    /// <summary>CodegenController#downloadCodegen：按预览的同一组文件打 ZIP（DEFLATE，不含目录项）。</summary>
    Task<byte[]> DownloadCodegenAsync(long tableId);
}

internal sealed class CodegenService(DbFactory dbFactory, AppClock clock, DataSourceConfigService dataSources) : ICodegenService
{
    public async Task<List<DatabaseTableRespVO>> GetDatabaseTableListAsync(long dataSourceConfigId, string? name, string? comment)
    {
        var all = await WithReaderAsync(dataSourceConfigId, reader => reader.ListTablesAsync()).ConfigureAwait(false);
        var imported = (await SelectTableListAsync(dbFactory.Create(), dataSourceConfigId).ConfigureAwait(false))
            .Select(table => table.TableName).ToHashSet(StringComparer.Ordinal);
        return
        [
            .. all.Where(table => string.IsNullOrEmpty(name) || table.Name.Contains(name, StringComparison.Ordinal))
                .Where(table => string.IsNullOrEmpty(comment) || table.Comment.Contains(comment, StringComparison.Ordinal))
                .Where(table => !imported.Contains(table.Name))
                .Select(table => new DatabaseTableRespVO { Name = table.Name, Comment = table.Comment }),
        ];
    }

    /// <summary>
    /// 表结构先在事务外读完（主库与本服务共用连接池），按原顺序处理时再报读取错误（与 Java 逐张读取时的第一个错误相同）。
    /// </summary>
    public async Task<List<long>> CreateCodegenListAsync(long? operatorId, string? author, CodegenCreateListReqVO request)
    {
        var dataSourceConfigId = request.DataSourceConfigId!.Value;
        var names = request.TableNames!;
        var reads = new List<(DbTableInfo? Info, Exception? Error)>(names.Count);
        if (names.Count > 0)
        {
            await WithReaderAsync(dataSourceConfigId, async reader =>
            {
                foreach (var name in names)
                {
                    try
                    {
                        reads.Add((await reader.GetTableAsync(name).ConfigureAwait(false), null));
                    }
#pragma warning disable CA1031 // 读取失败在该表的位置报出（之后的表不会被处理到）
                    catch (Exception e)
#pragma warning restore CA1031
                    {
                        reads.Add((null, e));
                        break;
                    }
                }
                return true;
            }).ConfigureAwait(false);
        }
        var now = clock.Now();
        return await dbFactory.InTransactionAsync(async db =>
        {
            var ids = new List<long>(reads.Count);
            foreach (var (info, error) in reads)
            {
                if (error is not null)
                {
                    throw new InvalidOperationException("读取表结构失败", error);
                }
                ids.Add(await CreateCodegenAsync(db, now, operatorId, author, dataSourceConfigId, info).ConfigureAwait(false));
            }
            return ids;
        }).ConfigureAwait(false);
    }

    /// <summary>CodegenServiceImpl#createCodegen0：校验、查重后插入表与字段；表没有主键时把第一列设为主键（默认值仍按非主键计算）。</summary>
    private static async Task<long> CreateCodegenAsync(ISqlSugarClient db, DateTime now, long? operatorId, string? author, long dataSourceConfigId,
        DbTableInfo? info)
    {
        ValidateTableInfo(info);
        var existing = await db.QueryableNoTenant<CodegenTableDO>()
            .Where(it => it.TableName == info!.Name && it.DataSourceConfigId == dataSourceConfigId).Take(2).ToListAsync().ConfigureAwait(false);
        if (existing.Count > 1)
        {
            // BaseMapperX#selectOne 查到多行时 MyBatis 抛 TooManyResultsException
            throw new InvalidOperationException($"表定义在数据源 {dataSourceConfigId} 下有多行（selectOne 期望一行）");
        }
        if (existing.Count == 1)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenTableExists);
        }
        var table = CodegenBuilder.BuildTable(info!);
        table.DataSourceConfigId = dataSourceConfigId;
        table.Scene = CodegenBuilder.SceneAdmin;
        table.FrontType = CodegenBuilder.FrontTypeVue3ElementPlus;
        table.Author = author;
        var tableId = await db.InsertAsync(table, now, operatorId).ConfigureAwait(false);
        var columns = CodegenBuilder.BuildColumns(tableId, info!.Fields);
        if (!info.HavePrimaryKey)
        {
            columns[0].PrimaryKey = true;
        }
        foreach (var column in columns)
        {
            await db.InsertAsync(column, now, operatorId).ConfigureAwait(false);
        }
        return tableId;
    }

    /// <summary>CodegenServiceImpl#validateTableInfo：表不存在、表注释为空、没有字段、第一个注释为空的字段。</summary>
    private static void ValidateTableInfo(DbTableInfo? info)
    {
        if (info is null)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenImportTableNull);
        }
        if (info.Comment.Length == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenTableInfoTableCommentIsNull);
        }
        if (info.Fields.Count == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenImportColumnsNull);
        }
        if (info.Fields.FirstOrDefault(field => field.Comment.Length == 0) is { } field)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenTableInfoColumnCommentIsNull, field.Name);
        }
    }

    /// <summary>
    /// CodegenServiceImpl#updateCodegen：表不存在报错；子表模板时校验主表与关联字段；再按 updateById（null 字段不更新）更新表与各字段。
    /// 字段不校验是否属于该表，编号为 null 的字段不更新。
    /// </summary>
    public async Task UpdateCodegenAsync(long? operatorId, CodegenUpdateReqVO request)
    {
        var table = request.Table!;
        var columns = request.Columns!;
        var now = clock.Now();
        await dbFactory.InTransactionAsync(async db =>
        {
            if (await SelectTableAsync(db, table.Id).ConfigureAwait(false) is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenTableNotExists);
            }
            if (table.TemplateType == CodegenBuilder.TemplateSub)
            {
                if (await SelectTableAsync(db, table.MasterTableId).ConfigureAwait(false) is null)
                {
                    throw ServiceException.Of(ErrorCodeConstants.CodegenMasterTableNotExists, table.MasterTableId);
                }
                var matched = false;
                foreach (var column in columns)
                {
                    // CollUtil.findOne 里 column.getId().equals(...)：null 成员或 null 编号时 NPE
                    var id = column?.Id ?? throw new InvalidOperationException("子表关联字段校验时字段或其编号为 null");
                    if (id == table.SubJoinColumnId)
                    {
                        matched = true;
                        break;
                    }
                }
                if (!matched)
                {
                    throw ServiceException.Of(ErrorCodeConstants.CodegenSubColumnNotExists, table.SubJoinColumnId);
                }
            }
            await UpdateTableAsync(db, now, operatorId, table).ConfigureAwait(false);
            // BeanUtils.toBean(list) 经 CollectionUtils.convertList 过滤 null 成员
            foreach (var column in columns)
            {
                if (column?.Id is { } columnId)
                {
                    await UpdateColumnAsync(db, now, operatorId, columnId, column).ConfigureAwait(false);
                }
            }
            return true;
        }).ConfigureAwait(false);
    }

    /// <summary>updateById（NOT_NULL 策略）：只更新非 null 的属性；dataSourceConfigId 不在请求里，不修改。</summary>
    private static Task<int> UpdateTableAsync(ISqlSugarClient db, DateTime now, long? operatorId, CodegenTableSaveReqVO request)
    {
        var id = request.Id!.Value;
        var update = db.UpdateableNoTenant<CodegenTableDO>();
        if (request.Scene is { } scene)
        {
            update = update.SetColumns(it => it.Scene == scene);
        }
        if (request.TableName is { } tableName)
        {
            update = update.SetColumns(it => it.TableName == tableName);
        }
        if (request.TableComment is { } tableComment)
        {
            update = update.SetColumns(it => it.TableComment == tableComment);
        }
        if (request.Remark is { } remark)
        {
            update = update.SetColumns(it => it.Remark == remark);
        }
        if (request.ModuleName is { } moduleName)
        {
            update = update.SetColumns(it => it.ModuleName == moduleName);
        }
        if (request.BusinessName is { } businessName)
        {
            update = update.SetColumns(it => it.BusinessName == businessName);
        }
        if (request.ClassName is { } className)
        {
            update = update.SetColumns(it => it.ClassName == className);
        }
        if (request.ClassComment is { } classComment)
        {
            update = update.SetColumns(it => it.ClassComment == classComment);
        }
        if (request.Author is { } author)
        {
            update = update.SetColumns(it => it.Author == author);
        }
        if (request.TemplateType is { } templateType)
        {
            update = update.SetColumns(it => it.TemplateType == templateType);
        }
        if (request.FrontType is { } frontType)
        {
            update = update.SetColumns(it => it.FrontType == frontType);
        }
        if (request.ParentMenuId is { } parentMenuId)
        {
            update = update.SetColumns(it => it.ParentMenuId == parentMenuId);
        }
        if (request.MasterTableId is { } masterTableId)
        {
            update = update.SetColumns(it => it.MasterTableId == masterTableId);
        }
        if (request.SubJoinColumnId is { } subJoinColumnId)
        {
            update = update.SetColumns(it => it.SubJoinColumnId == subJoinColumnId);
        }
        if (request.SubJoinMany is { } subJoinMany)
        {
            update = update.SetColumns(it => it.SubJoinMany == subJoinMany);
        }
        if (request.TreeParentColumnId is { } treeParentColumnId)
        {
            update = update.SetColumns(it => it.TreeParentColumnId == treeParentColumnId);
        }
        if (request.TreeNameColumnId is { } treeNameColumnId)
        {
            update = update.SetColumns(it => it.TreeNameColumnId == treeNameColumnId);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    /// <summary>updateById（NOT_NULL 策略）：dictType、example 为 null 时不更新；tableId 照写（不校验字段是否属于该表）。</summary>
    private static Task<int> UpdateColumnAsync(ISqlSugarClient db, DateTime now, long? operatorId, long id, CodegenColumnSaveReqVO request)
    {
        var tableId = request.TableId!.Value;
        var columnName = request.ColumnName!;
        var dataType = request.DataType!;
        var columnComment = request.ColumnComment!;
        var nullable = request.Nullable!.Value;
        var primaryKey = request.PrimaryKey!.Value;
        var ordinalPosition = request.OrdinalPosition!.Value;
        var javaType = request.JavaType!;
        var javaField = request.JavaField!;
        var createOperation = request.CreateOperation!.Value;
        var updateOperation = request.UpdateOperation!.Value;
        var listOperation = request.ListOperation!.Value;
        var listOperationCondition = request.ListOperationCondition!;
        var listOperationResult = request.ListOperationResult!.Value;
        var htmlType = request.HtmlType!;
        var update = db.UpdateableNoTenant<CodegenColumnDO>()
            .SetColumns(it => it.TableId == tableId)
            .SetColumns(it => it.ColumnName == columnName)
            .SetColumns(it => it.DataType == dataType)
            .SetColumns(it => it.ColumnComment == columnComment)
            .SetColumns(it => it.Nullable == nullable)
            .SetColumns(it => it.PrimaryKey == primaryKey)
            .SetColumns(it => it.OrdinalPosition == ordinalPosition)
            .SetColumns(it => it.JavaType == javaType)
            .SetColumns(it => it.JavaField == javaField)
            .SetColumns(it => it.CreateOperation == createOperation)
            .SetColumns(it => it.UpdateOperation == updateOperation)
            .SetColumns(it => it.ListOperation == listOperation)
            .SetColumns(it => it.ListOperationCondition == listOperationCondition)
            .SetColumns(it => it.ListOperationResult == listOperationResult)
            .SetColumns(it => it.HtmlType == htmlType);
        if (request.DictType is { } dictType)
        {
            update = update.SetColumns(it => it.DictType == dictType);
        }
        if (request.Example is { } example)
        {
            update = update.SetColumns(it => it.Example == example);
        }
        return update.UpdateFill(now, operatorId).Where(it => it.Id == id).ExecuteCommandAsync();
    }

    /// <summary>
    /// CodegenServiceImpl#syncCodegenFromDB：按库里的字段重建发生变化的字段。比较排序时库字段从 0 起、已导入字段从 1 起，所以已有字段每次都
    /// 判为修改（全部删除后按库重建），与 Java 相同。
    /// </summary>
    public async Task SyncCodegenFromDBAsync(long? operatorId, long tableId)
    {
        var table = await SelectTableAsync(dbFactory.Create(), tableId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.CodegenTableNotExists);
        var info = await WithReaderAsync(table.DataSourceConfigId, reader => reader.GetTableAsync(table.TableName)).ConfigureAwait(false);
        ValidateTableInfo(info);
        var now = clock.Now();
        await dbFactory.InTransactionAsync(async db =>
        {
            var existing = await SelectColumnsAsync(db, tableId).ConfigureAwait(false);
            var byName = new Dictionary<string, CodegenColumnDO>(StringComparer.Ordinal);
            foreach (var column in existing)
            {
                byName.TryAdd(column.ColumnName, column); // convertMap 重复键保留第一个
            }
            var modified = new HashSet<string>(StringComparer.Ordinal);
            var dbNames = new HashSet<string>(StringComparer.Ordinal);
            for (var index = 0; index < info!.Fields.Count; index++)
            {
                var field = info.Fields[index];
                dbNames.Add(field.Name);
                if (!byName.TryGetValue(field.Name, out var column))
                {
                    continue;
                }
                var same = field.JdbcType == column.DataType && field.Nullable == column.Nullable && field.KeyFlag == column.PrimaryKey
                    && field.Comment == column.ColumnComment;
                if (!same || column.OrdinalPosition != index)
                {
                    modified.Add(field.Name);
                }
            }
            var deleteIds = existing.Where(column => !dbNames.Contains(column.ColumnName) || modified.Contains(column.ColumnName))
                .Select(column => column.Id).ToList();
            var added = info.Fields.Where(field => !byName.ContainsKey(field.Name) || modified.Contains(field.Name)).ToList();
            if (added.Count == 0 && deleteIds.Count == 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenSyncNoneChange);
            }
            foreach (var column in CodegenBuilder.BuildColumns(tableId, added))
            {
                await db.InsertAsync(column, now, operatorId).ConfigureAwait(false);
            }
            if (deleteIds.Count > 0)
            {
                await db.UpdateableNoTenant<CodegenColumnDO>().Where(it => deleteIds.Contains(it.Id)).MarkDeletedAsync(now, operatorId)
                    .ConfigureAwait(false);
            }
            return true;
        }).ConfigureAwait(false);
    }

    /// <summary>CodegenServiceImpl#deleteCodegen：表定义 deleteById（写 updater、update_time），字段按 table_id 条件删除（只改 deleted）。</summary>
    public async Task DeleteCodegenAsync(long? operatorId, long tableId)
    {
        var now = clock.Now();
        await dbFactory.InTransactionAsync(async db =>
        {
            if (await SelectTableAsync(db, tableId).ConfigureAwait(false) is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenTableNotExists);
            }
            await db.UpdateableNoTenant<CodegenTableDO>().Where(it => it.Id == tableId).MarkDeletedAsync(now, operatorId).ConfigureAwait(false);
            await db.UpdateableNoTenant<CodegenColumnDO>().Where(it => it.TableId == tableId).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
            return true;
        }).ConfigureAwait(false);
    }

    /// <summary>
    /// CodegenServiceImpl#deleteCodegenList：不校验是否存在；表定义 deleteByIds，字段按 table_id IN 删除。null 成员匹配不到行；空集合
    /// （<c>tableIds=</c>）时 deleteByIds 不执行、随后删除字段的 <c>IN ()</c> 语法错误，按系统异常。
    /// </summary>
    public async Task DeleteCodegenListAsync(long? operatorId, LongList tableIds)
    {
        if (tableIds.IsEmpty)
        {
            throw new InvalidOperationException("代码生成批量删除的编号集合为空，删除字段时生成的 IN () 语法错误");
        }
        var ids = tableIds.Values.ToList();
        if (ids.Count == 0)
        {
            return; // 只有 null 成员：两条 SQL 都匹配不到行
        }
        var now = clock.Now();
        await dbFactory.InTransactionAsync(async db =>
        {
            await db.UpdateableNoTenant<CodegenTableDO>().Where(it => ids.Contains(it.Id)).MarkDeletedAsync(now, operatorId).ConfigureAwait(false);
            await db.UpdateableNoTenant<CodegenColumnDO>().Where(it => ids.Contains(it.TableId)).MarkDeletedWithoutFillAsync().ConfigureAwait(false);
            return true;
        }).ConfigureAwait(false);
    }

    public async Task<List<CodegenTableRespVO>> GetCodegenTableListAsync(long dataSourceConfigId) =>
        [.. (await SelectTableListAsync(dbFactory.Create(), dataSourceConfigId).ConfigureAwait(false)).Select(CodegenTableRespVO.Of)];

    /// <summary>CodegenTableMapper#selectPage：表名、表描述、类名模糊匹配，创建时间区间，按更新时间倒序。</summary>
    public async Task<PageResult<CodegenTableRespVO>> GetCodegenTablePageAsync(CodegenTablePageReqVO request)
    {
        var db = dbFactory.Create();
        var begin = request.CreateTime is { Length: > 0 } range ? range[0] : null;
        var end = request.CreateTime is { Length: > 1 } range2 ? range2[1] : null;
        var page = await PageQueries.SelectPageAsync(
            () => db.QueryableNoTenant<CodegenTableDO>()
                .WhereIF(StringUtils.HasText(request.TableName), it => it.TableName.Contains(request.TableName!))
                .WhereIF(StringUtils.HasText(request.TableComment), it => it.TableComment.Contains(request.TableComment!))
                .WhereIF(StringUtils.HasText(request.ClassName), it => it.ClassName.Contains(request.ClassName!))
                .WhereIF(begin is not null, it => it.CreateTime >= begin)
                .WhereIF(end is not null, it => it.CreateTime <= end),
            request, query => query.OrderBy(it => it.UpdateTime, OrderByType.Desc)).ConfigureAwait(false);
        return page.Map(CodegenTableRespVO.Of);
    }

    /// <summary>表不存在时 table 为 null、columns 照常按编号查（BeanUtils.toBean(null) 为 null），不报错。</summary>
    public async Task<CodegenDetailRespVO> GetCodegenDetailAsync(long tableId)
    {
        var db = dbFactory.Create();
        var table = await SelectTableAsync(db, tableId).ConfigureAwait(false);
        var columns = await SelectColumnsAsync(db, tableId).ConfigureAwait(false);
        return new CodegenDetailRespVO
        {
            Table = table is null ? null : CodegenTableRespVO.Of(table),
            Columns = [.. columns.Select(CodegenColumnRespVO.Of)],
        };
    }

    public async Task<List<CodegenPreviewRespVO>> PreviewCodegenAsync(long tableId) =>
        [.. (await GenerationCodesAsync(tableId).ConfigureAwait(false)).Select(file => new CodegenPreviewRespVO { FilePath = file.Path, Code = file.Code })];

    public async Task<byte[]> DownloadCodegenAsync(long tableId) => Zip(await GenerationCodesAsync(tableId).ConfigureAwait(false), clock.Now());

    /// <summary>hutool ZipUtil.zip：按生成顺序写入各文件（DEFLATED，不写目录项）。</summary>
    internal static byte[] Zip(IReadOnlyList<CodegenFile> files, DateTime modified)
    {
        using var buffer = new MemoryStream();
        using (var archive = new ZipArchive(buffer, ZipArchiveMode.Create, leaveOpen: true, entryNameEncoding: Encoding.UTF8))
        {
            foreach (var file in files)
            {
                var entry = archive.CreateEntry(file.Path, CompressionLevel.Optimal);
                entry.LastWriteTime = new DateTimeOffset(DateTime.SpecifyKind(modified, DateTimeKind.Unspecified), TimeSpan.Zero);
                using var stream = entry.Open();
                var bytes = Encoding.UTF8.GetBytes(file.Code);
                stream.Write(bytes, 0, bytes.Length);
            }
        }
        return buffer.ToArray();
    }

    /// <summary>
    /// CodegenServiceImpl#generationCodes：校验表与字段存在、主表的子表与关联字段，取数据源的数据库类型，再生成代码。数据源不存在时 Java 取
    /// getUrl 空指针，按系统异常。不支持的前端与模板类型（见 CodegenEngine.SupportsTemplate）在这些校验之后返回「功能未实现」。
    /// </summary>
    private async Task<List<CodegenFile>> GenerationCodesAsync(long tableId)
    {
        var db = dbFactory.Create();
        var table = await SelectTableAsync(db, tableId).ConfigureAwait(false)
            ?? throw ServiceException.Of(ErrorCodeConstants.CodegenTableNotExists);
        var columns = await SelectColumnsAsync(db, tableId).ConfigureAwait(false);
        if (columns.Count == 0)
        {
            throw ServiceException.Of(ErrorCodeConstants.CodegenColumnNotExists);
        }
        var subTables = new List<CodegenTableDO>();
        var subColumnsList = new List<List<CodegenColumnDO>>();
        if (CodegenBuilder.IsMasterTemplate(table.TemplateType))
        {
            subTables = await db.QueryableNoTenant<CodegenTableDO>()
                .Where(it => it.TemplateType == CodegenBuilder.TemplateSub && it.MasterTableId == tableId)
                .OrderBy(it => it.Id).ToListAsync().ConfigureAwait(false);
            if (subTables.Count == 0)
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenMasterGenerationFailNoSubTable);
            }
            foreach (var sub in subTables)
            {
                var subColumns = await SelectColumnsAsync(db, sub.Id).ConfigureAwait(false);
                if (!subColumns.Any(column => column.Id == sub.SubJoinColumnId))
                {
                    throw ServiceException.Of(ErrorCodeConstants.CodegenSubColumnNotExists, sub.Id);
                }
                subColumnsList.Add(subColumns);
            }
        }
        var config = await dataSources.GetDataSourceConfigInternalAsync(table.DataSourceConfigId).ConfigureAwait(false)
            ?? throw new InvalidOperationException($"数据源({table.DataSourceConfigId}) 不存在，无法取数据库类型");
        if (subTables.Count > 0)
        {
            ValidateMasterSymbols(table, columns, subTables);
        }
        return CodegenEngine.Execute(CodegenMetaReader.DbTypeOfUrl(config.Url), table, columns, subTables, subColumnsList);
    }

    /// <summary>
    /// CodegenEngine#initBindingMap 对主子表的命名检查：子表规范化类名与主表、其它子表重复（013）；MASTER_NORMAL、MASTER_INNER 时子表属性名
    /// 与主表字段重复（014）。
    /// </summary>
    internal static void ValidateMasterSymbols(CodegenTableDO table, IReadOnlyList<CodegenColumnDO> columns, IReadOnlyList<CodegenTableDO> subTables)
    {
        var simpleClassName = CodegenNaming.EqualsIgnoreCase(table.ClassName, table.ModuleName)
            ? table.ClassName
            : CodegenNaming.RemovePrefix(table.ClassName, CodegenNaming.UpperFirst(table.ModuleName));
        var symbols = new HashSet<string>(StringComparer.Ordinal) { simpleClassName };
        var merge = table.TemplateType is CodegenBuilder.TemplateMasterNormal or CodegenBuilder.TemplateMasterInner;
        var fields = merge ? columns.Select(column => column.JavaField).ToHashSet(StringComparer.Ordinal) : [];
        foreach (var sub in subTables)
        {
            var name = CodegenNaming.RemovePrefix(sub.ClassName, CodegenNaming.UpperFirst(sub.ModuleName));
            if (!symbols.Add(name))
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenMasterTableNameDuplicate, name);
            }
            var field = CodegenNaming.LowerFirst(name) + (sub.SubJoinMany == true ? "s" : "");
            if (merge && !fields.Add(field))
            {
                throw ServiceException.Of(ErrorCodeConstants.CodegenMasterTableFieldDuplicate, field);
            }
        }
    }

    /// <summary>
    /// 打开数据源读取表结构。数据源不存在、数据库类型不支持、连不上都按系统异常（Java 分别是 Assert.notNull 的
    /// IllegalArgumentException 与 Generator 建连失败）。编号 0 用本服务主库连接池里的连接。
    /// </summary>
    private async Task<T> WithReaderAsync<T>(long dataSourceConfigId, Func<CodegenMetaReader, Task<T>> read)
    {
        var config = await dataSources.GetDataSourceConfigInternalAsync(dataSourceConfigId).ConfigureAwait(false)
            ?? throw new InvalidOperationException($"数据源({dataSourceConfigId}) 不存在！");
        DbConnection connection;
        string kind;
        if (dataSourceConfigId == MasterDataSource.IdMaster)
        {
            connection = dbFactory.CreateConnection();
            kind = dbFactory.Dialect switch
            {
                DbDialect.PostgreSql => JdbcUrl.PostgreSql,
                DbDialect.SqlServer => JdbcUrl.SqlServer,
                _ => JdbcUrl.MySql,
            };
            try
            {
                await connection.OpenAsync().ConfigureAwait(false);
            }
            catch
            {
                await connection.DisposeAsync().ConfigureAwait(false);
                throw;
            }
        }
        else
        {
            (connection, kind) = await JdbcConnections.OpenAsync(config.Url, config.Username, config.Password ?? "").ConfigureAwait(false);
        }
        await using (connection.ConfigureAwait(false))
        {
            return await read(new CodegenMetaReader(connection, kind)).ConfigureAwait(false);
        }
    }

    /// <summary>CodegenTableMapper#selectById：不存在（含 id 为 null）时为 null。</summary>
    private static async Task<CodegenTableDO?> SelectTableAsync(ISqlSugarClient db, long? id)
    {
        if (id is not { } value)
        {
            return null;
        }
        var rows = await db.QueryableNoTenant<CodegenTableDO>().Where(it => it.Id == value).Take(1).ToListAsync().ConfigureAwait(false);
        return rows.Count == 0 ? null : rows[0];
    }

    /// <summary>CodegenColumnMapper#selectListByTableId：按 ordinal_position 升序。</summary>
    private static Task<List<CodegenColumnDO>> SelectColumnsAsync(ISqlSugarClient db, long tableId) =>
        db.QueryableNoTenant<CodegenColumnDO>().Where(it => it.TableId == tableId).OrderBy(it => it.OrdinalPosition).ToListAsync();

    /// <summary>CodegenTableMapper#selectListByDataSourceConfigId（没有排序条件，这里按主键）。</summary>
    private static Task<List<CodegenTableDO>> SelectTableListAsync(ISqlSugarClient db, long dataSourceConfigId) =>
        db.QueryableNoTenant<CodegenTableDO>().Where(it => it.DataSourceConfigId == dataSourceConfigId).OrderBy(it => it.Id).ToListAsync();
}
