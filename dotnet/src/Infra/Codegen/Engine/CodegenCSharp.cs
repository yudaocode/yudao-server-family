using System.Globalization;
using System.Text;
using Yudao.Module.Infra.Codegen.Meta;

namespace Yudao.Module.Infra.Codegen.Engine;

/// <summary>
/// 生成 C# 后端代码时的包级信息，代替 Java 的 DO、VO、Mapper、Service、Controller 模板（同 Go <c>engine_go.go</c> 的分工）。
/// 文件放在 <c>dotnet/src/{模块}/{业务}/</c>，命名空间同目录；生成的代码按本仓库的写法：DO 继承
/// <c>TenantBaseDO</c>（假定表带 BaseDO 审计列与 tenant_id），Service 用 <c>TenantQueryable</c> 按租户读写，删除写删除人。
/// 类型对应：Long → long；Integer、Short、Byte → int；Boolean → bool（库里 bit）；LocalDateTime、Date → DateTime（响应为毫秒时间戳）；
/// LocalDate → DO 仍为 DateTime（读写库同 LocalDateTime），保存请求与响应为 DateOnly（响应同 Java LocalDateSerializer 输出 [年,月,日]）；
/// BigDecimal、Double、Float → decimal（请求里按数字原文的字符串接收）；String 与其它类型 → string；多选字段（CodegenHelper#isCollection）
/// → List（JSON 数组文本，SqlSugar IsJson）。主键一律按 long 生成。所有可选值都可为 null。
/// </summary>
internal sealed class CodegenCsContext
{
    /// <summary>
    /// DO、VO 里固定的成员名（含 object 的公开与受保护方法），字段生成的属性与它们重名时改用带序号的名字（<see cref="Create"/>）。
    /// </summary>
    private static readonly string[] FixedMembers = ["Id", "TenantId", "Creator", "CreateTime", "Updater", "UpdateTime", "Deleted", "Of",
        "PageNo", "PageSize", "PageSizeNone", "Equals", "GetHashCode", "GetType", "ToString", "MemberwiseClone", "Finalize"];

    public required string Namespace { get; init; }

    /// <summary>以 <c>/</c> 结尾的目录。</summary>
    public required string Dir { get; init; }

    public required string Class { get; init; }

    public required string ServiceVar { get; init; }

    public required string TableLiteral { get; init; }

    public required string CommentXml { get; init; }

    public required string TableNameXml { get; init; }

    public required string RouteLiteral { get; init; }

    /// <summary>接口文档的分组与各接口的说明，文字同 Java 的 @Tag、@Operation。</summary>
    public required IReadOnlyDictionary<string, string> Docs { get; init; }

    public required bool AdminScene { get; init; }

    public required string PkColumnLiteral { get; init; }

    public required string PkJsonLiteral { get; init; }

    public required string PkCommentXml { get; init; }

    public required string NotExistsMessageLiteral { get; init; }

    public string? TreeParent { get; init; }

    public string? TreeName { get; init; }

    public IReadOnlyDictionary<string, string> TreeErrors { get; init; } = new Dictionary<string, string>();

    public required IReadOnlyList<CodegenCsColumn> ModelColumns { get; init; }

    public required IReadOnlyList<CodegenCsColumn> SaveColumns { get; init; }

    public required IReadOnlyList<CodegenCsColumn> RespColumns { get; init; }

    public required IReadOnlyList<CodegenCsColumn> PageColumns { get; init; }

    /// <summary>本表（主表还含各子表）的保存请求里有 BigDecimal、Double、Float 字段：Service 里要 <c>ParseDecimal</c>。</summary>
    public bool HasDecimalSave => SaveColumns.Any(column => column.Kind == "decimal" && !column.IsCollection)
        || Subs.Any(sub => sub.Cs.HasDecimalSave);

    public bool HasCollectionSave => SaveColumns.Any(column => column.IsCollection) || Subs.Any(sub => sub.Cs.HasCollectionSave);

    public bool HasRawQuery => PageColumns.Any(column => column.QueryRaw);

    public bool HasJsonQuery => PageColumns.Any(column => column.IsCollection);

    /// <summary>有模糊查询（<c>StringUtils.HasText</c>）时 Service 文件要 Common.Util。</summary>
    public bool HasLikeQuery => PageColumns.Any(column => column.QueryUsesStringUtils);

    /// <summary>查询对象里有 BigDecimal 字段时 Dtos 文件要 Common.Util。</summary>
    public bool HasBigDecimalQuery => PageColumns.Any(column => column.QueryType.StartsWith("BigDecimal?", StringComparison.Ordinal));

    /// <summary>分页请求有带 <c>[JavaSchema]</c> 的日期标量条件（Dtos 引 <c>Web.Binding</c>）。</summary>
    public bool HasJavaSchemaQuery => PageColumns.Any(column => column.QueryAttribute.Length > 0);

    /// <summary>Service 文件要不要 System.Globalization、System.Text.Json。</summary>
    public bool NeedsGlobalization => HasDecimalSave || HasJsonQuery || Subs.Any(sub => sub.JoinKind == "string");

    public bool NeedsJson => HasCollectionSave || HasJsonQuery;

    /// <summary>子表（主表模板里的各个子表，按子表编号升序）；子表自己的上下文与单表、主表的上下文没有子表。</summary>
    public IReadOnlyList<CodegenCsSub> Subs { get; private set; } = [];

    public bool HasSubs => Subs.Count > 0;

    /// <summary>MASTER_NORMAL、MASTER_INNER：子表随主表一起保存（主表的创建、更新带上子表，查询子表按关联字段）。</summary>
    public bool WritesSubs { get; private set; }

    /// <summary>MASTER_ERP：子表有自己的分页、创建、更新、删除、批量删除与详情接口。</summary>
    public bool HasErpSubs { get; private set; }

    /// <summary>已被主表占用的 C# 属性名（主表 SaveReqVO 里的子表属性要避开）。</summary>
    internal HashSet<string> TakenProperties { get; init; } = [];

    /// <summary>全部字段（含主键与 BaseDO 字段）。</summary>
    internal IReadOnlyList<CodegenCsColumn> AllColumns { get; init; } = [];

    /// <summary>一对一子表已存在时的错误文案（MASTER_ERP 创建）。</summary>
    public required string ExistsMessageLiteral { get; init; }

    /// <summary>把子表挂到主表上：主表模板 NORMAL、INNER 时 SaveReqVO 带上子表，ERP 时子表有自己的接口与错误码。</summary>
    internal void LinkSubs(IReadOnlyList<CodegenContext> subs, int templateType)
    {
        WritesSubs = subs.Count > 0 && templateType is CodegenBuilder.TemplateMasterNormal or CodegenBuilder.TemplateMasterInner;
        HasErpSubs = templateType == CodegenBuilder.TemplateMasterErp && subs.Count > 0;
        var classes = new Dictionary<string, string>(StringComparer.Ordinal) { [Class] = "主表" };
        var linked = new List<CodegenCsSub>(subs.Count);
        foreach (var sub in subs)
        {
            if (classes.TryGetValue(sub.Cs.Class, out var owner))
            {
                throw new InvalidOperationException($"子表 {sub.Table.TableName} 的类名 {sub.Cs.Class} 与{owner}重复，无法生成 C# 代码");
            }
            classes[sub.Cs.Class] = "子表 " + sub.Table.TableName;
            var stem = PropertyName(sub.FieldName);
            var property = stem;
            for (var suffix = 2; !TakenProperties.Add(property); suffix++)
            {
                property = stem + suffix.ToString(CultureInfo.InvariantCulture);
            }
            linked.Add(new CodegenCsSub(sub, property));
        }
        Subs = linked;
    }

    /// <summary>页面查询前要先取出的时间范围。</summary>
    public IEnumerable<CodegenCsColumn> RangeColumns => PageColumns.Where(column => column.QueryRange);

    /// <summary>页面查询前要先换成 DateTime 的日期条件。</summary>
    public IEnumerable<CodegenCsColumn> DateValueColumns => PageColumns.Where(column => column.QueryValueVar.Length > 0);

    public required string PermissionCreate { get; init; }

    public required string PermissionUpdate { get; init; }

    public required string PermissionDelete { get; init; }

    public required string PermissionQuery { get; init; }

    public required string PermissionExport { get; init; }

    public required string ExcelFile { get; init; }

    public bool HasExcelJson => RespColumns.Any(column => column.IsCollection && column.Source.DictType.Length == 0);

    internal static CodegenCsContext Create(CodegenContext ctx)
    {
        var table = ctx.Table;
        // 子表生成在主表的命名空间与目录里（同 Python 的做法：子表的类与主表在同一个包）
        var masterCs = ctx.Master?.Cs;
        var module = masterCs is null ? Identifier(CodegenNaming.UpperFirst(table.ModuleName)) : "子表";
        var business = masterCs is null ? Identifier(CodegenNaming.UpperFirst(table.BusinessName)) : "子表";
        var @class = Identifier(ctx.SimpleClassName);
        if (module.Length == 0 || business.Length == 0 || @class.Length == 0)
        {
            throw new InvalidOperationException("模块名、业务名、类名转换后不是合法的 C# 标识符，无法生成 C# 代码");
        }
        var join = ctx.JoinColumn;
        var reserved = new HashSet<string>(FixedMembers, StringComparer.Ordinal)
        {
            @class + "DO", @class + "SaveReqVO", @class + "PageReqVO", @class + "RespVO",
        };
        var primary = ctx.PrimaryColumn;
        bool IsBase(CodegenGenColumn column) => !ReferenceEquals(column, primary) && CodegenBuilder.BaseDOFields.Contains(column.JavaField);
        // 模型字段（非主键、非 BaseDO）：每个不同的 javaField 对应唯一的属性名，JSON 名仍是 javaField、列仍是原列。按 PropertyName 得到的名字
        // 与固定成员或前面的字段重名时（_1 与 x_1 都是 X1，fooBar 与 foo_bar 都是 FooBar），后出现的加序号 2、3…，序号名避开所有字段的原名。
        // javaField 与前面的字段（含主键、BaseDO）完全相同时 JSON 名冲突，Java 生成的类也编译不过，该字段不进 C# 文件。
        var natural = ctx.Columns.Where(column => !ReferenceEquals(column, primary) && !IsBase(column))
            .Select(column => PropertyName(column.JavaField)).ToHashSet(StringComparer.Ordinal);
        var taken = new HashSet<string>(reserved, StringComparer.Ordinal);
        var jsonNames = new HashSet<string>(StringComparer.Ordinal);
        foreach (var column in ctx.Columns.Where(column => ReferenceEquals(column, primary) || IsBase(column)))
        {
            jsonNames.Add(column.JavaField);
        }
        var all = new List<CodegenCsColumn>();
        var modelColumns = new List<CodegenCsColumn>();
        foreach (var column in ctx.Columns)
        {
            if (ReferenceEquals(column, primary) || IsBase(column))
            {
                var fixedName = ReferenceEquals(column, primary) ? "Id" : CodegenNaming.UpperFirst(column.JavaField);
                all.Add(new CodegenCsColumn(column, fixedName, ReferenceEquals(column, primary), !ReferenceEquals(column, primary)));
                continue;
            }
            if (!jsonNames.Add(column.JavaField))
            {
                continue;
            }
            var property = PropertyName(column.JavaField);
            if (!taken.Add(property))
            {
                var stem = property;
                for (var suffix = 2; ; suffix++)
                {
                    property = stem + suffix.ToString(CultureInfo.InvariantCulture);
                    if (!natural.Contains(property) && taken.Add(property))
                    {
                        break;
                    }
                }
            }
            var model = new CodegenCsColumn(column, property, false, false);
            all.Add(model);
            modelColumns.Add(model);
        }
        var inModel = modelColumns.ToHashSet();
        bool Usable(CodegenCsColumn column) => column.Primary || column.Base || inModel.Contains(column);
        static List<CodegenCsColumn> Distinct(IEnumerable<CodegenCsColumn> columns)
        {
            var names = new HashSet<string>(StringComparer.Ordinal);
            return [.. columns.Where(column => names.Add(column.Property))];
        }
        var pageColumns = Distinct(all.Where(column => column.Source.ListOperation && Usable(column)));
        for (var i = 0; i < pageColumns.Count; i++)
        {
            pageColumns[i].InitQuery(i);
        }
        // Java 子表保存按 DO 绑定全部业务字段。树表的父编号和名称用于层级校验。
        var saveColumns = modelColumns
            .Where(column => masterCs is not null || column.Source.CreateOperation || column.Source.UpdateOperation
                || ReferenceEquals(column.Source, ctx.TreeParentColumn) || ReferenceEquals(column.Source, ctx.TreeNameColumn))
            .ToList();
        for (var i = 0; i < saveColumns.Count; i++)
        {
            saveColumns[i].InitSave(i);
            saveColumns[i].IsJoin = join is not null && ReferenceEquals(saveColumns[i].Source, join);
        }
        // 子表的响应带上编辑要用的字段（Java 子表直接返回 DO）；主表与单表只带列表展示字段
        bool InResponse(CodegenCsColumn column) => column.Source.ListOperationResult || (masterCs is not null && column.Primary)
            || (masterCs is not null && (column.Source.CreateOperation || column.Source.UpdateOperation || (join is not null && ReferenceEquals(column.Source, join))));
        var prefix = table.Scene == CodegenBuilder.SceneApp ? "app-api" : "admin-api";
        return new CodegenCsContext
        {
            Namespace = masterCs?.Namespace ?? "Yudao.Module." + module + "." + business,
            Dir = masterCs?.Dir ?? "dotnet/src/" + module + "/" + business + "/",
            Class = @class,
            TakenProperties = taken,
            AllColumns = all,
            ExistsMessageLiteral = CsQuote(table.ClassComment + "已存在"),
            ServiceVar = CodegenNaming.LowerFirst(@class) + "Service",
            TableLiteral = CsQuote(table.TableName),
            CommentXml = CommentXmlOf(table.ClassComment),
            TableNameXml = CommentXmlOf(table.TableName),
            RouteLiteral = CsQuote(prefix + ctx.BaseURL),
            Docs = new Dictionary<string, string>
            {
                ["Tag"] = CsQuote($"{(table.Scene == CodegenBuilder.SceneApp ? "用户 APP" : "管理后台")} - {table.ClassComment}"),
                ["Create"] = CsQuote($"创建{table.ClassComment}"),
                ["Update"] = CsQuote($"更新{table.ClassComment}"),
                ["Delete"] = CsQuote($"删除{table.ClassComment}"),
                ["DeleteList"] = CsQuote($"批量删除{table.ClassComment}"),
                ["Get"] = CsQuote($"获得{table.ClassComment}"),
                ["List"] = CsQuote($"获得{table.ClassComment}列表"),
                ["Page"] = CsQuote($"获得{table.ClassComment}分页"),
                ["Export"] = CsQuote($"导出{table.ClassComment} Excel"),
            },
            AdminScene = table.Scene != CodegenBuilder.SceneApp,
            PkColumnLiteral = CsQuote(primary?.ColumnName ?? "id"),
            PkJsonLiteral = CsQuote(primary?.JavaField ?? "id"),
            PkCommentXml = CommentXmlOf(primary?.ColumnComment ?? "编号"),
            NotExistsMessageLiteral = CsQuote(table.ClassComment + "不存在"),
            TreeParent = ctx.IsTree ? all.Single(c => ReferenceEquals(c.Source, ctx.TreeParentColumn)).Property : null,
            TreeName = ctx.IsTree ? all.Single(c => ReferenceEquals(c.Source, ctx.TreeNameColumn)).Property : null,
            TreeErrors = ctx.IsTree ? new Dictionary<string, string>
            {
                ["HasChildren"] = CsQuote($"存在存在子{table.ClassComment}，无法删除"),
                ["ParentNotExists"] = CsQuote($"父级{table.ClassComment}不存在"),
                ["ParentError"] = CsQuote($"不能设置自己为父{table.ClassComment}"),
                ["NameDuplicate"] = CsQuote($"已经存在该{ctx.TreeNameColumn!.ColumnComment}的{table.ClassComment}"),
                ["ParentIsChild"] = CsQuote($"不能设置自己的子{table.ClassName}为父{table.ClassName}"),
            } : new Dictionary<string, string>(),
            ModelColumns = modelColumns,
            SaveColumns = saveColumns,
            RespColumns = Distinct(all.Where(column => InResponse(column) && Usable(column))),
            PageColumns = pageColumns,
            PermissionCreate = CsQuote(ctx.PermissionPrefix + ":create"),
            PermissionUpdate = CsQuote(ctx.PermissionPrefix + ":update"),
            PermissionDelete = CsQuote(ctx.PermissionPrefix + ":delete"),
            PermissionQuery = CsQuote(ctx.PermissionPrefix + ":query"),
            PermissionExport = CsQuote(ctx.PermissionPrefix + ":export"),
            ExcelFile = CsQuote(table.ClassComment + ".xls"),
        };
    }

    /// <summary>
    /// Java 属性名转 C# 属性名（重名前的原名）：ASCII 字母、数字以外的字符（<c>_</c>、<c>$</c>、中文等）都作分隔，各段首字母大写再拼接，
    /// 以数字开头时加 <c>X</c>，没有 ASCII 字母与数字时为 <c>Field</c>。例：<c>_1</c>、<c>x_1</c> 为 X1，<c>$price</c> 为 Price。
    /// </summary>
    internal static string PropertyName(string javaField)
    {
        var segments = new List<string>();
        var start = -1;
        for (var i = 0; i <= javaField.Length; i++)
        {
            var letter = i < javaField.Length && char.IsAsciiLetterOrDigit(javaField[i]);
            if (letter && start < 0)
            {
                start = i;
            }
            else if (!letter && start >= 0)
            {
                segments.Add(CodegenNaming.UpperFirst(javaField[start..i]));
                start = -1;
            }
        }
        var name = string.Concat(segments);
        return name.Length == 0 ? "Field" : char.IsAsciiDigit(name[0]) ? "X" + name : name;
    }

    /// <summary>类名、命名空间段：去掉 ASCII 字母与数字以外的字符，以数字开头时加 <c>X</c>（同 Go、PHP 的类名处理）。</summary>
    internal static string Identifier(string text)
    {
        var name = new string([.. text.Where(char.IsAsciiLetterOrDigit)]);
        return name.Length > 0 && char.IsAsciiDigit(name[0]) ? "X" + name : name;
    }

    /// <summary>C# 普通字符串字面量（含引号）。</summary>
    internal static string CsQuote(string text)
    {
        var builder = new StringBuilder(text.Length + 2).Append('"');
        foreach (var c in text)
        {
            switch (c)
            {
                case '"':
                    builder.Append("\\\"");
                    break;
                case '\\':
                    builder.Append("\\\\");
                    break;
                case '\n':
                    builder.Append("\\n");
                    break;
                case '\r':
                    builder.Append("\\r");
                    break;
                case '\t':
                    builder.Append("\\t");
                    break;
                default:
                    if (char.IsControl(c) || c is '\u2028' or '\u2029' or '\u0085')
                    {
                        builder.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
                    }
                    else
                    {
                        builder.Append(c);
                    }
                    break;
            }
        }
        return builder.Append('"').ToString();
    }

    /// <summary>XML 文档注释里的单行文字：换行换成空格，转义 &amp;、&lt;、&gt;。</summary>
    internal static string CommentXmlOf(string text)
    {
        var builder = new StringBuilder(text.Length);
        foreach (var c in text)
        {
            builder.Append(c switch
            {
                '&' => "&amp;",
                '<' => "&lt;",
                '>' => "&gt;",
                _ when char.IsControl(c) || c is '\u2028' or '\u2029' or '\u0085' => " ",
                _ => c.ToString(),
            });
        }
        return builder.ToString();
    }
}

/// <summary>
/// 主表模板里的一个子表（生成在主表的 C# 文件里）：子表自己的类（DO、SaveReqVO、RespVO、ERP 的 PageReqVO）来自子表的 <see cref="Cs"/>，
/// 这里是子表与主表的关联：主表 SaveReqVO 里的属性、关联字段的类型与由主表编号换算的写法、接口路径。
/// 主键是 long，关联字段必须能表示主键。日期、布尔或集合列无法表示主键，生成代码在转换处明确报错，避免误删无关行。
/// </summary>
internal sealed class CodegenCsSub
{
    internal CodegenCsSub(CodegenContext ctx, string property)
    {
        Ctx = ctx;
        Cs = ctx.Cs;
        Many = ctx.Many;
        Property = property;
        var join = ctx.JoinColumn ?? throw new InvalidOperationException("子表没有关联字段");
        var column = Cs.AllColumns.FirstOrDefault(item => ReferenceEquals(item.Source, join))
            ?? throw new InvalidOperationException($"子表 {ctx.Table.TableName} 的关联字段 {join.JavaField} 与其它字段重名");
        JoinPrimary = column.Primary;
        JoinProperty = column.Property;
        JoinType = column.DoType;
        var bare = JoinType.TrimEnd('?');
        JoinKind = bare switch
        {
            "long" => "long",
            "int" => "int",
            "string" => "string",
            "decimal" => "decimal",
            "bool" => "bool",
            _ => "other",
        };
        JoinParamType = JoinKind is "decimal" or "other" ? "string" : bare;
        JoinFromParameter = JoinKind switch
        {
            "decimal" => "ParseDecimal(parentId)",
            "other" => "throw new NotSupportedException(\"请选择可存储主表编号的关联字段\")",
            _ => "parentId",
        };
        JoinFromMaster = JoinKind switch
        {
            "int" => "checked((int)id)",
            "string" => "id.ToString(CultureInfo.InvariantCulture)",
            "bool" or "other" => "throw new NotSupportedException(\"请选择可存储主表编号的关联字段\")",
            _ => "id",
        };
        LookupType = Many ? $"IReadOnlyList<{Cs.Class}RespVO>" : $"{Cs.Class}RespVO?";
        JoinJsonLiteral = CodegenCsContext.CsQuote(join.JavaField);
        JoinCommentXml = CodegenCsContext.CommentXmlOf(join.ColumnComment);
        JoinMethod = CodegenCsContext.PropertyName(join.JavaField);
        JsonLiteral = CodegenCsContext.CsQuote(ctx.FieldName);
        CommentXml = CodegenCsContext.CommentXmlOf(ctx.Table.ClassComment);
        SaveType = Many ? $"List<{Cs.Class}SaveReqVO>?" : $"{Cs.Class}SaveReqVO?";
        LookupName = Many ? $"{Cs.Class}ListBy{JoinMethod}" : $"{Cs.Class}By{JoinMethod}";
        var strike = ctx.SimpleClassNameStrikeCase;
        RouteLookup = CodegenCsContext.CsQuote(strike + (Many ? "/list-by-" : "/get-by-") + ctx.JoinStrikeCase);
        RoutePage = CodegenCsContext.CsQuote(strike + "/page");
        RouteCreate = CodegenCsContext.CsQuote(strike + "/create");
        RouteUpdate = CodegenCsContext.CsQuote(strike + "/update");
        RouteDelete = CodegenCsContext.CsQuote(strike + "/delete");
        RouteDeleteList = CodegenCsContext.CsQuote(strike + "/delete-list");
        RouteGet = CodegenCsContext.CsQuote(strike + "/get");
    }

    internal CodegenContext Ctx { get; }

    /// <summary>子表自己的 C# 上下文（类名、DO 与 DTO 字段）。</summary>
    public CodegenCsContext Cs { get; }

    /// <summary>一对多（subJoinMany）。</summary>
    public bool Many { get; }

    /// <summary>主表 SaveReqVO 里的子表属性名（一对多为集合）。</summary>
    public string Property { get; }

    public string JsonLiteral { get; }

    public string CommentXml { get; }

    public string SaveType { get; }

    /// <summary>子表以主键作为关联字段。</summary>
    public bool JoinPrimary { get; }

    /// <summary>关联字段在子表 DO 里的 C# 属性名。</summary>
    public string JoinProperty { get; }

    /// <summary>关联字段在子表 DO 里的 C# 类型（含 <c>?</c>）。</summary>
    public string JoinType { get; }

    public string JoinKind { get; }

    /// <summary>接口参数的类型（不带 <c>?</c>）。</summary>
    public string JoinParamType { get; }

    public string JoinFromParameter { get; }

    public string LookupType { get; }

    /// <summary>由主表编号（变量名 <c>id</c>）换算成关联字段值的表达式。</summary>
    public string JoinFromMaster { get; }

    public string JoinJsonLiteral { get; }

    public string JoinCommentXml { get; }

    /// <summary>方法名里的关联字段名（Java 的 <c>StudentId</c>）。</summary>
    public string JoinMethod { get; }

    /// <summary>方法名里子表加关联字段的部分：<c>{类名}ListBy{关联}</c>（一对多）、<c>{类名}By{关联}</c>（一对一）。</summary>
    public string LookupName { get; }

    public string RouteLookup { get; }

    public string RoutePage { get; }

    public string RouteCreate { get; }

    public string RouteUpdate { get; }

    public string RouteDelete { get; }

    public string RouteDeleteList { get; }

    public string RouteGet { get; }
}

/// <summary>一个字段在 C# 文件里的类型与写法。</summary>
internal sealed class CodegenCsColumn
{
    internal CodegenCsColumn(CodegenGenColumn source, string property, bool primary, bool @base)
    {
        Source = source;
        Property = property;
        Primary = primary;
        Base = @base;
        IsCollection = source.IsCollection && !primary && !@base;
        Kind = primary ? "long" : KindOf(source.JavaType);
        JsonLiteral = CodegenCsContext.CsQuote(source.JavaField);
        ColumnLiteral = CodegenCsContext.CsQuote(source.ColumnName);
        CommentXml = CodegenCsContext.CommentXmlOf(source.ColumnComment);
        CollectionElement = Kind switch
        {
            "long" => "long",
            "int" => "int",
            _ => "string",
        };
        if (IsCollection)
        {
            DoType = "List<" + CollectionElement + ">?";
            SaveType = DoType;
            RespType = DoType;
        }
        else if (primary)
        {
            DoType = "long";
            SaveType = "long?";
            RespType = "long";
        }
        else if (@base)
        {
            DoType = source.JavaField switch
            {
                "createTime" or "updateTime" => "DateTime",
                "tenantId" => "long",
                "deleted" => "bool",
                _ => "string?",
            };
            SaveType = DoType;
            RespType = DoType;
        }
        else
        {
            DoType = Kind switch
            {
                "long" => "long?",
                "int" => "int?",
                "bool" => "bool?",
                "time" or "date" => "DateTime?",
                "decimal" => "decimal?",
                _ => "string?",
            };
            SaveType = Kind switch
            {
                "decimal" => "string?",
                "date" => "DateOnly?",
                _ => DoType,
            };
            RespType = Kind == "date" ? "DateOnly?" : DoType;
        }
        RespValue = RespType == "DateOnly?"
            ? $"row.{property}.HasValue ? DateOnly.FromDateTime(row.{property}.Value) : null"
            : "row." + property;
        // SaveReqVO：非空且非主键时，字符串与集合 @NotEmpty，其余 @NotNull
        if (!source.Nullable && !source.PrimaryKey)
        {
            var attribute = source.JavaType == "String" || IsCollection ? "NotEmpty" : "NotNull";
            Validation = "[" + attribute + "(" + CodegenCsContext.CsQuote(source.ColumnComment + "不能为空") + ")]";
        }
    }

    public CodegenGenColumn Source { get; }

    public string Property { get; }

    public bool Primary { get; }

    public bool Base { get; }

    public bool IsCollection { get; }

    /// <summary>long、int、bool、time（LocalDateTime、Date）、date（LocalDate）、decimal、string；多选字段是元素的类型。</summary>
    public string Kind { get; }

    public string JsonLiteral { get; }

    public string ColumnLiteral { get; }

    public string CommentXml { get; }

    public string DoType { get; }

    public string SaveType { get; }

    public string RespType { get; }

    public string RespValue { get; }

    /// <summary>Java respVO.vm 的 @ExcelProperty 与字典、集合转换器。</summary>
    public string ExcelFactory
    {
        get
        {
            var hasDict = Source.DictType.Length > 0;
            if (IsCollection)
            {
                return hasDict ? "MultiDict" : "Text";
            }
            return RespType.TrimEnd('?') switch
            {
                "long" => hasDict ? "Dict" : "LongText",
                "int" => hasDict ? "Dict" : "Number",
                "bool" => hasDict ? "DictBool" : "Boolean",
                "DateTime" => hasDict ? "DictDateTime" : "DateTime",
                "DateOnly" => hasDict ? "DictDate" : "DateTime",
                "decimal" => hasDict ? "DictDecimal" : "DecimalNumber",
                _ => hasDict ? "DictText" : "Text",
            };
        }
    }

    private string CollectionElement { get; }

    public string ExcelElement => ExcelFactory == "MultiDict" ? ", " + CollectionElement : "";

    public string ExcelArguments
    {
        get
        {
            var header = CodegenCsContext.CsQuote(Source.ColumnComment);
            var dict = ExcelFactory.Contains("Dict", StringComparison.Ordinal) ? ", " + CodegenCsContext.CsQuote(Source.DictType) : "";
            var value = "row." + Property;
            if (IsCollection && Source.DictType.Length == 0)
            {
                value += " is { } items ? JsonSerializer.Serialize(items, JsonOptions) : null";
            }
            else if (RespType == "DateOnly?" && Source.DictType.Length == 0)
            {
                value += "?.ToDateTime(TimeOnly.MinValue)";
            }
            return $"{header}{dict}, row => {value}";
        }
    }

    /// <summary>SaveReqVO 上的校验特性，没有时为空串。</summary>
    public string Validation { get; } = "";

    /// <summary>是子表的关联字段（更新时不改）。</summary>
    public bool IsJoin { get; internal set; }

    /// <summary>DO 属性上的 SugarColumn 特性。</summary>
    public string SugarColumn => "[SugarColumn(ColumnName = " + ColumnLiteral + (IsCollection ? ", IsJson = true" : "")
        + (DoType.EndsWith('?') ? ", IsNullable = true" : "") + ")]";

    /// <summary>创建时从请求取值的表达式。</summary>
    public string SaveValue { get; private set; } = "";

    /// <summary>更新时写入非 null 值的语句（缩进 8 个空格，多行）。</summary>
    public string UpdateStatement { get; private set; } = "";

    public string QueryType { get; private set; } = "";

    /// <summary>
    /// 分页请求属性上的绑定特性：日期标量条件为 <c>[JavaSchema]</c>（Java pageReqVO.vm 的字段带 <c>@Schema</c>、不带 <c>@DateTimeFormat</c>，
    /// 转换失败文案的目标类型为 <c>[@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime]</c>），否则为空串。
    /// </summary>
    public string QueryAttribute { get; private set; } = "";

    /// <summary>查询条件是否写成原生 SQL 片段（查询值的类型与 DO 属性不同，或比较符不适用于该类型）。</summary>
    public bool QueryRaw { get; private set; }

    public bool QueryRange { get; private set; }

    public bool QueryUsesStringUtils { get; private set; }

    /// <summary>分页查询里的 <c>.WhereIF(...)</c>（以换行开头，缩进 16 个空格）。</summary>
    public string QueryWhere { get; private set; } = "";

    /// <summary>时间范围的两个局部变量名前缀。</summary>
    public string RangeVar { get; private set; } = "";

    /// <summary>取范围两端时追加的表达式（LocalDate 为 <c>?.ToDateTime(TimeOnly.MinValue)</c>）。</summary>
    public string RangeElement { get; private set; } = "";

    /// <summary>日期（LocalDate）非 BETWEEN 条件先换成 DateTime 的局部变量名，其它字段为空串。</summary>
    public string QueryValueVar { get; private set; } = "";

    internal static string KindOf(string javaType) => javaType switch
    {
        "Long" => "long",
        "Integer" or "Short" or "Byte" => "int",
        "Boolean" => "bool",
        "LocalDateTime" or "Date" => "time",
        "LocalDate" => "date",
        "BigDecimal" or "Double" or "Float" => "decimal",
        _ => "string",
    };

    internal void InitSave(int index)
    {
        var request = "request." + Property;
        if (IsCollection)
        {
            SaveValue = request;
            // SqlSugar 的 IsJson 只在实体插入时序列化，按列更新时自己写 JSON 文本
            UpdateStatement = $"        if ({request} is {{ }} value{index})\n        {{\n"
                + $"            update = update.SetColumns({ColumnLiteral}, JsonSerializer.Serialize(value{index}, JsonOptions));\n        }}";
            return;
        }
        if (Kind == "decimal")
        {
            SaveValue = "ParseDecimal(" + request + ")";
            UpdateStatement = $"        if ({request} is {{ }} value{index})\n        {{\n"
                + $"            var parsed{index} = decimal.Parse(value{index}, NumberStyles.Float, CultureInfo.InvariantCulture);\n"
                + $"            update = update.SetColumns(it => it.{Property} == parsed{index});\n        }}";
            return;
        }
        if (Kind == "date")
        {
            SaveValue = request + "?.ToDateTime(TimeOnly.MinValue)";
            UpdateStatement = $"        if ({request} is {{ }} value{index})\n        {{\n"
                + $"            var date{index} = value{index}.ToDateTime(TimeOnly.MinValue);\n"
                + $"            update = update.SetColumns(it => it.{Property} == date{index});\n        }}";
            return;
        }
        SaveValue = request;
        UpdateStatement = $"        if ({request} is {{ }} value{index})\n        {{\n"
            + $"            update = update.SetColumns(it => it.{Property} == value{index});\n        }}";
    }

    /// <summary>
    /// 分页查询条件（Java mapper.vm 的 listCondition 宏与 LambdaQueryWrapperX）：集合字段按 JSON 数组包含（!= 为空或不包含）；时间、日期与
    /// 数值字段 BETWEEN 按范围；字符串、布尔字段的 BETWEEN 按相等（同 Go）；LIKE 按字符串（非字符串字段的 LIKE 在 Java 生成的 Mapper 里编译不过：
    /// likeIfPresent 的值是 String）；查询值与 DO 属性类型一致且比较符适用时写成表达式，否则写成
    /// 原生 SQL 片段（列名按运行时的库加引号：<c>db.QuoteName</c>，MySQL 反引号、PostgreSQL 双引号；值走参数，数值参数带类型）。
    /// 日期（LocalDate）的非 BETWEEN 条件同 Java pageReqVO.vm 的不带注解 LocalDate，请求为 <c>DateOnly?</c>，先换成当日零点再按 DO 属性比较；
    /// 日期时间（LocalDateTime）的非 BETWEEN 条件为不带注解的 <c>DateTime?</c>，按表达式比较。
    /// </summary>
    internal void InitQuery(int index)
    {
        var request = "request." + Property;
        var param = "p" + index.ToString(CultureInfo.InvariantCulture);
        var condition = Source.ListOperationCondition;
        if (IsCollection)
        {
            QueryType = Kind switch
            {
                "long" => "long?",
                "int" => "int?",
                _ => "string?",
            };
            QueryRaw = true;
            var present = Kind == "string" ? $"!string.IsNullOrEmpty({request})" : $"{request} is not null";
            var contains = $"({{c}} = @{param}_0 OR {{c}} LIKE @{param}_1 OR {{c}} LIKE @{param}_2 OR {{c}} LIKE @{param}_3)";
            var sql = condition == "!=" ? $"({{c}} IS NULL OR NOT {contains})" : contains;
            QueryWhere = $"\n                .WhereIF({present}, {RawSql(sql)}, JsonArrayContains({CodegenCsContext.CsQuote("@" + param)}, {request}))";
            return;
        }
        if (condition == "BETWEEN" && Kind is "time" or "date")
        {
            // Java 的范围同为 @DateTimeFormat(yyyy-MM-dd HH:mm:ss)；LocalDate[] 由绑定器按 LocalDate 转换，这里换成当日零点
            QueryType = Kind == "date" ? "DateOnly?[]?" : "DateTime?[]?";
            QueryRange = true;
            RangeVar = CodegenNaming.LowerFirst(Property);
            RangeElement = Kind == "date" ? "?.ToDateTime(TimeOnly.MinValue)" : "";
            QueryWhere = $"\n                .WhereIF({RangeVar}Begin is not null, it => it.{Property} >= {RangeVar}Begin)"
                + $"\n                .WhereIF({RangeVar}End is not null, it => it.{Property} <= {RangeVar}End)";
            return;
        }
        if (condition == "BETWEEN" && NumberQueryType is { } elementType)
        {
            // Java pageReqVO.vm 生成 @DateTimeFormat 的 Integer[]、Long[]、BigDecimal[] 等，Mapper 的 betweenIfPresent 取前两项：
            // 两端都有为闭区间，只有一端为不小于或不大于
            QueryType = elementType + "[]?";
            QueryRange = true;
            RangeVar = CodegenNaming.LowerFirst(Property);
            RangeElement = "";
            if (NumberQueryType == "BigDecimal?")
            {
                QueryRaw = true;
                QueryWhere = $"\n                .WhereBigDecimal(db, {ColumnLiteral}, \">=\", {RangeVar}Begin, \"{param}_0\")"
                    + $"\n                .WhereBigDecimal(db, {ColumnLiteral}, \"<=\", {RangeVar}End, \"{param}_1\")";
                return;
            }
            if (NumberQueryTyped)
            {
                QueryWhere = $"\n                .WhereIF({RangeVar}Begin is not null, it => it.{Property} >= {RangeVar}Begin)"
                    + $"\n                .WhereIF({RangeVar}End is not null, it => it.{Property} <= {RangeVar}End)";
                return;
            }
            QueryRaw = true;
            QueryWhere = $"\n                .WhereIF({RangeVar}Begin is not null, {RawSql($"{{c}} >= @{param}_0")}, new {{ {param}_0 = {RangeVar}Begin }})"
                + $"\n                .WhereIF({RangeVar}End is not null, {RawSql($"{{c}} <= @{param}_1")}, new {{ {param}_1 = {RangeVar}End }})";
            return;
        }
        if (condition == "LIKE")
        {
            QueryType = "string?";
            QueryUsesStringUtils = true;
            if (Kind == "string" && !IsCollection)
            {
                QueryWhere = $"\n                .WhereIF(StringUtils.HasText({request}), it => it.{Property}!.Contains({request}!))";
                return;
            }
            QueryRaw = true;
            QueryWhere = $"\n                .WhereIF(StringUtils.HasText({request}), {RawSql($"{{c}} LIKE CONCAT('%', @{param}, '%')")}, new {{ {param} = {request} }})";
            return;
        }
        var op = condition switch
        {
            "!=" => "!=",
            ">" or ">=" or "<" or "<=" => condition,
            _ => "==",
        };
        QueryType = NumberQueryType ?? Kind switch
        {
            "bool" => "bool?",
            "date" => "DateOnly?",
            "time" => "DateTime?",
            _ => "string?",
        };
        if (QueryType is "DateOnly?" or "DateTime?")
        {
            QueryAttribute = "[JavaSchema]";
        }
        if (Kind == "date")
        {
            QueryValueVar = CodegenNaming.LowerFirst(Property) + "Value";
            QueryWhere = $"\n                .WhereIF({QueryValueVar} is not null, it => it.{Property} {op} {QueryValueVar})";
            return;
        }
        var presentCheck = QueryType == "string?" ? $"!string.IsNullOrEmpty({request})" : $"{request} is not null";
        var typed = NumberQueryTyped || Kind == "time" || (Kind is "string" or "bool" && op is "==" or "!=");
        if (typed)
        {
            QueryWhere = $"\n                .WhereIF({presentCheck}, it => it.{Property} {op} {request})";
            return;
        }
        QueryRaw = true;
        var sqlOp = op switch
        {
            "==" => "=",
            "!=" => "<>",
            _ => op,
        };
        if (QueryType == "BigDecimal?")
        {
            QueryWhere = $"\n                .WhereBigDecimal(db, {ColumnLiteral}, \"{sqlOp}\", {request}, \"{param}\")";
            return;
        }
        QueryWhere = $"\n                .WhereIF({presentCheck}, {RawSql($"{{c}} {sqlOp} @{param}")}, new {{ {param} = {request} }})";
    }

    /// <summary>
    /// 数值字段查询值的 C# 类型，照 Java pageReqVO.vm 的 javaType：Long 为 <c>long?</c>，Integer、Short、Byte 为 <c>int?</c>，BigDecimal 为
    /// <c>BigDecimal?</c>（同 Java 不受 decimal 范围限制，比较由 <c>Db/BigDecimalConditions.WhereBigDecimal</c> 按精确值交给数据库），
    /// Double 为 <c>double?</c>，Float 为 <c>float?</c>（绑定照 Spring 对各自类型的转换，参数类型同 MyBatis 的 setBigDecimal、setDouble、
    /// setFloat）；其它字段为 null。
    /// </summary>
    private string? NumberQueryType => Kind switch
    {
        "long" => "long?",
        "int" => "int?",
        "decimal" => Source.JavaType switch
        {
            "Double" => "double?",
            "Float" => "float?",
            _ => "BigDecimal?",
        },
        _ => null,
    };

    /// <summary>
    /// 数值查询值与 DO 属性的类型相同、可写成表达式（DO 的 BigDecimal、Double、Float 都是 decimal?：Double、Float 写成带类型参数的原生 SQL，
    /// BigDecimal 写成 WhereBigDecimal）。
    /// </summary>
    private bool NumberQueryTyped => NumberQueryType is "long?" or "int?";

    /// <summary>
    /// 原生 SQL 片段的 C# 表达式：<paramref name="template"/> 里的 <c>{c}</c> 换成运行时按库加引号的列名 <c>db.QuoteName("列名")</c>，
    /// 其余部分为字符串字面量，用 + 连接。
    /// </summary>
    private string RawSql(string template)
    {
        var column = "db.QuoteName(" + CodegenCsContext.CsQuote(Source.ColumnName) + ")";
        var parts = template.Split("{c}");
        var pieces = new List<string>();
        for (var i = 0; i < parts.Length; i++)
        {
            if (parts[i].Length > 0)
            {
                pieces.Add(CodegenCsContext.CsQuote(parts[i]));
            }
            if (i < parts.Length - 1)
            {
                pieces.Add(column);
            }
        }
        return string.Join(" + ", pieces);
    }
}
