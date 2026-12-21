using System.Collections.Concurrent;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;
using Scriban;
using Scriban.Runtime;
using Yudao.Framework.Common.Exceptions;
using Yudao.Module.Infra.Codegen.Meta;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Codegen.Engine;

/// <summary>生成的一个文件；按 Java 的生成顺序排列。</summary>
internal sealed record CodegenFile(string Path, string Code);

/// <summary>
/// 代码生成引擎，对应 Java CodegenEngine（Velocity 模板）。模板用 Scriban 改写，放在 <c>Codegen/Templates</c> 作为嵌入资源：
/// 模板里的代码写在 <c>&lt;% %&gt;</c> 之间（避免与 Vue 的 <c>{{ }}</c>、C# 的大括号冲突），加载时转换成 Scriban 语法，其余文字原样
/// 输出；只含控制语句（if、else、end、for、赋值、注释）的行连同行首空白与换行一起去掉，模拟 Velocity 的指令行（同 Go
/// <c>gobbleDirectiveLines</c>）。支持 Vue3 Element Plus（frontType 20）、Vben2（30）与单表（ONE）、子表单独生成（SUB）、主子表（MASTER_NORMAL、
/// MASTER_ERP、MASTER_INNER）、树表（TREE），其它前端返回「功能未实现」；Java 配置固定为
/// deleteBatchEnable=true、importEnable=false、unitTestEnable=false、voType=VO（yudao-server 的 application.yaml）。后端生成本仓库
/// 风格的 C# 代码代替 Java（子表的类写在主表的文件里）；sql/sql.sql 与 Vue 文件与 Java 逐字节一致（单测对照 Java 实跑）。
/// </summary>
internal static class CodegenEngine
{
    private const string Left = "<%";
    private const string Right = "%>";

    /// <summary>后端模板：C# 文件，然后是 sql/sql.sql（Java 先后端、后前端）。vmPath 为空的按 C# 处理，不做 prettyCode。</summary>
    private static readonly (string Name, string VmPath, Func<CodegenContext, string> Path)[] ServerTemplates =
    [
        ("cs-do.tpl", "", ctx => ctx.Cs.Dir + ctx.Cs.Class + "DO.cs"),
        ("cs-dtos.tpl", "", ctx => ctx.Cs.Dir + ctx.Cs.Class + "Dtos.cs"),
        ("cs-service.tpl", "", ctx => ctx.Cs.Dir + ctx.Cs.Class + "Service.cs"),
        ("cs-controller.tpl", "", ctx => ctx.Cs.Dir + ctx.Cs.Class + "Controller.cs"),
        ("cs-errorcodes.tpl", "", ctx => ctx.Cs.Dir + ctx.Cs.Class + "ErrorCodes.cs"),
        ("sql.tpl", "codegen/sql/sql.vm", _ => "sql/sql.sql"),
    ];

    private const string ComponentsVm = "codegen/vue3/views/components/";

    /// <summary>主子表的子表表单组件（generateSubCode，逐个子表生成）：按主表模板取模板与 Java 的模板路径（INNER 的 form_sub_inner 直接引用 form_sub_normal）。</summary>
    private static readonly Dictionary<int, (string Name, string VmPath)> SubFormTemplates = new()
    {
        [CodegenBuilder.TemplateMasterNormal] = ("vue3-form-sub-normal.tpl", ComponentsVm + "form_sub_normal.vue.vm"),
        [CodegenBuilder.TemplateMasterInner] = ("vue3-form-sub-normal.tpl", ComponentsVm + "form_sub_inner.vue.vm"),
        [CodegenBuilder.TemplateMasterErp] = ("vue3-form-sub-erp.tpl", ComponentsVm + "form_sub_erp.vue.vm"),
    };

    /// <summary>主子表的子表列表组件（MASTER_NORMAL 没有；INNER 的 list_sub_inner 直接引用 list_sub_erp）。</summary>
    private static readonly Dictionary<int, (string Name, string VmPath)> SubListTemplates = new()
    {
        [CodegenBuilder.TemplateMasterInner] = ("vue3-list-sub.tpl", ComponentsVm + "list_sub_inner.vue.vm"),
        [CodegenBuilder.TemplateMasterErp] = ("vue3-list-sub.tpl", ComponentsVm + "list_sub_erp.vue.vm"),
    };

    private static readonly ConcurrentDictionary<string, Template> Templates = new(StringComparer.Ordinal);

    /// <summary>支持的组合：Vue3 Element Plus、Vben2，单表、树表、子表单独生成与主子表的三种主表模板（其它前端返回「功能未实现」）。</summary>
    internal static bool SupportsTemplate(CodegenTableDO table) =>
        table.FrontType is CodegenBuilder.FrontTypeVue3ElementPlus or CodegenBuilder.FrontTypeVue3Vben2AntdSchema
        && table.TemplateType is CodegenBuilder.TemplateOne or CodegenBuilder.TemplateTree or CodegenBuilder.TemplateSub
            or CodegenBuilder.TemplateMasterNormal or CodegenBuilder.TemplateMasterErp or CodegenBuilder.TemplateMasterInner;

    /// <summary>一个要生成的文件：模板、Java 模板路径（prettyCode 用）、输出路径，主子表的子表组件带上当前子表。</summary>
    private sealed record PlanItem(string Name, string VmPath, string Path, CodegenContext? Sub);

    /// <summary>
    /// CodegenEngine#execute 的文件顺序：后端（C# 代替 Java，子表的类写在主表的文件里）、sql/sql.sql、index.vue、主表表单，再逐个子表生成
    /// 表单组件、列表组件，最后 api 的 index.ts。
    /// </summary>
    private static List<PlanItem> Plan(CodegenContext ctx)
    {
        var plan = new List<PlanItem>();
        foreach (var (name, vmPath, pathOf) in ServerTemplates)
        {
            plan.Add(new PlanItem(name, vmPath, pathOf(ctx), null));
        }
        var vben = ctx.Table.FrontType == CodegenBuilder.FrontTypeVue3Vben2AntdSchema;
        var root = ctx.UiRoot + (vben ? "vben/src/" : "vue3/src/");
        var module = ctx.Table.ModuleName + "/" + ctx.Table.BusinessName + "/";
        var views = root + "views/" + module;
        var api = root + "api/" + module + "index.ts";
        if (vben)
        {
            plan.Add(new PlanItem("vben2-data.tpl", "codegen/vue3_vben/views/data.ts.vm", views + ctx.ClassNameVar + ".data.ts", null));
            plan.Add(new PlanItem("vben2-index.tpl", "codegen/vue3_vben/views/index.vue.vm", views + "index.vue", null));
            plan.Add(new PlanItem("vben2-form.tpl", "codegen/vue3_vben/views/form.vue.vm", views + ctx.SimpleClassName + "Modal.vue", null));
            plan.Add(new PlanItem("vben2-api.tpl", "codegen/vue3_vben/api/api.ts.vm", api, null));
            return plan;
        }
        plan.Add(new PlanItem("vue3-index.tpl", "codegen/vue3/views/index.vue.vm", views + "index.vue", null));
        plan.Add(new PlanItem("vue3-form.tpl", "codegen/vue3/views/form.vue.vm", views + ctx.SimpleClassName + "Form.vue", null));
        if (ctx.IsMaster)
        {
            var templateType = ctx.Table.TemplateType;
            foreach (var (components, suffix) in new[] { (SubFormTemplates, "Form.vue"), (SubListTemplates, "List.vue") })
            {
                if (components.TryGetValue(templateType, out var component))
                {
                    plan.AddRange(ctx.Subs.Select(sub =>
                        new PlanItem(component.Name, component.VmPath, views + "components/" + sub.SimpleClassName + suffix, sub)));
                }
            }
        }
        plan.Add(new PlanItem("vue3-api.tpl", "codegen/vue3/api/api.ts.vm", api, null));
        return plan;
    }

    /// <summary>
    /// CodegenEngine#execute：先后端（C# 代替 Java）与 sql/sql.sql，再前端。不支持的前端类型或模板类型按「功能未实现」返回
    /// （调用方在 Java 的各项校验之后调用）。主表模板（NORMAL、ERP、INNER）时 <paramref name="subTables"/> 与 <paramref name="subColumns"/>
    /// 是各子表及其字段（按子表编号升序，一一对应），其它模板类型不使用。
    /// </summary>
    internal static List<CodegenFile> Execute(string dbType, CodegenTableDO table, IReadOnlyList<CodegenColumnDO> columns,
        IReadOnlyList<CodegenTableDO>? subTables = null, IReadOnlyList<IReadOnlyList<CodegenColumnDO>>? subColumns = null)
    {
        if (!SupportsTemplate(table))
        {
            throw ServiceException.Of(GlobalErrorCodes.NotImplemented);
        }
        var ctx = CodegenContext.Create(dbType, table, columns, subTables ?? [], subColumns ?? []);
        var files = new List<CodegenFile>();
        var seen = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var item in Plan(ctx))
        {
            var source = item.Sub is null ? item.Name : $"{item.Name}[{item.Sub.Table.TableName}]";
            // CodegenEngine#registerGeneratedSource：路径重复时报错
            if (!seen.TryAdd(item.Path, source))
            {
                throw new InvalidOperationException($"生成文件路径重复：{item.Path}，来源模板：{seen[item.Path]}、{source}");
            }
            var code = Render(item.Name, ctx, item.Sub);
            files.Add(new CodegenFile(item.Path, item.VmPath.Length == 0 ? code : PrettyCode(code, item.VmPath)));
        }
        return files;
    }

    private static string Render(string name, CodegenContext ctx, CodegenContext? sub)
    {
        var template = Templates.GetOrAdd(name, Load);
        var globals = new ScriptObject();
        globals.Import(ctx, renamer: member => member.Name);
        if (sub is not null)
        {
            globals.SetValue("Sub", sub, true);
        }
        var context = new TemplateContext
        {
            MemberRenamer = member => member.Name,
            StrictVariables = true,
            LoopLimit = 100_000,
        };
        context.PushGlobal(globals);
        return template.Render(context);
    }

    private static Template Load(string name)
    {
        var resource = "Yudao.Module.Infra.Codegen.Templates." + name;
        using var stream = typeof(CodegenEngine).Assembly.GetManifestResourceStream(resource)
            ?? throw new InvalidOperationException("缺少代码生成模板 " + resource);
        using var reader = new StreamReader(stream, Encoding.UTF8);
        var template = Template.Parse(ToScriban(reader.ReadToEnd()), name);
        if (template.HasErrors)
        {
            throw new InvalidOperationException($"代码生成模板 {name} 解析失败：{string.Join("; ", template.Messages)}");
        }
        return template;
    }

    /// <summary>
    /// 模板转换成 Scriban：先去掉指令行（<see cref="GobbleDirectiveLines"/>），再把文字放进 Scriban 的原样输出块 <c>{%{ }%}</c>，
    /// <c>&lt;% x %&gt;</c> 换成 <c>{{ x }}</c>。
    /// </summary>
    internal static string ToScriban(string source)
    {
        source = GobbleDirectiveLines(source);
        var builder = new StringBuilder(source.Length + 256);
        var index = 0;
        while (index < source.Length)
        {
            var start = source.IndexOf(Left, index, StringComparison.Ordinal);
            var text = start < 0 ? source[index..] : source[index..start];
            if (text.Length > 0)
            {
                if (text.Contains("}%}", StringComparison.Ordinal))
                {
                    throw new InvalidOperationException("模板文字里不能出现 }%}");
                }
                AppendText(builder, text);
            }
            if (start < 0)
            {
                break;
            }
            var end = source.IndexOf(Right, start + Left.Length, StringComparison.Ordinal);
            if (end < 0)
            {
                throw new InvalidOperationException("模板缺少 %>");
            }
            builder.Append("{{").Append(source, start + Left.Length, end - start - Left.Length).Append("}}");
            index = end + Right.Length;
            // -%> 后的空白须在文字包进原样输出块之前去掉，否则 Scriban 的空白控制符碰到块起始符就停了。
            if (source[end - 1] == '-')
            {
                while (index < source.Length && char.IsWhiteSpace(source[index]))
                {
                    index++;
                }
            }
        }
        return builder.ToString();
    }

    /// <summary>
    /// 文字放进原样输出块。紧挨块开头、结尾的 <c>-</c>、<c>~</c> 会被 Scriban 当作空白控制符吃掉，这两处的字符改用字符串表达式输出。
    /// </summary>
    private static void AppendText(StringBuilder builder, string text)
    {
        var rest = text.TrimStart('-', '~');
        var head = text[..^rest.Length];
        var trimmed = rest.TrimEnd('-', '~');
        var tail = rest[trimmed.Length..];
        rest = trimmed;
        if (head.Length > 0)
        {
            builder.Append("{{\"").Append(head).Append("\"}}");
        }
        if (rest.Length > 0)
        {
            builder.Append("{%{").Append(rest).Append("}%}");
        }
        if (tail.Length > 0)
        {
            builder.Append("{{\"").Append(tail).Append("\"}}");
        }
    }

    /// <summary>
    /// 模拟 Velocity 2 的 space gobbling（lines 模式）：一行里除首尾空白外只有控制语句时，去掉这一行的首尾空白与换行，只留语句本身。
    /// 输出语句与文字所在的行原样保留。
    /// </summary>
    internal static string GobbleDirectiveLines(string source)
    {
        var builder = new StringBuilder(source.Length);
        var index = 0;
        while (index < source.Length)
        {
            var newline = source.IndexOf('\n', index);
            var line = newline < 0 ? source[index..] : source[index..(newline + 1)];
            index += line.Length;
            builder.Append(DirectiveOnly(line) ?? line);
        }
        return builder.ToString();
    }

    private static string? DirectiveOnly(string line)
    {
        var body = line.TrimEnd('\n').TrimEnd('\r').Trim(' ', '\t');
        if (body.Length == 0)
        {
            return null;
        }
        var actions = new StringBuilder();
        while (body.Length > 0)
        {
            if (!body.StartsWith(Left, StringComparison.Ordinal))
            {
                return null;
            }
            var end = body.IndexOf(Right, Left.Length, StringComparison.Ordinal);
            if (end < 0 || !IsControlStatement(body[Left.Length..end]))
            {
                return null;
            }
            actions.Append(body, 0, end + Right.Length);
            body = body[(end + Right.Length)..].TrimStart(' ', '\t');
        }
        return actions.ToString();
    }

    private static readonly Regex Assignment = new(@"^[A-Za-z_$][\w.]*\s*=(?!=)", RegexOptions.CultureInvariant);

    private static bool IsControlStatement(string inner)
    {
        var text = inner.Trim();
        return text is "end" or "else" or "break" or "continue"
            || text.StartsWith('#')
            || Assignment.IsMatch(text)
            || text.StartsWith("if ", StringComparison.Ordinal)
            || text.StartsWith("else if ", StringComparison.Ordinal)
            || text.StartsWith("for ", StringComparison.Ordinal);
    }

    private static readonly Regex TrailingCommaBrace = new(@",\r?\n}", RegexOptions.CultureInvariant);
    private static readonly Regex TrailingCommaIndentBrace = new(@",\r?\n  }", RegexOptions.CultureInvariant);
    private static readonly Regex BlankLineSpaces = new(@"^[\t ]+$", RegexOptions.Multiline | RegexOptions.CultureInvariant);

    /// <summary>CodegenEngine#prettyCode：去掉 Vue 里多余的逗号与未使用的导入。</summary>
    internal static string PrettyCode(string content, string vmPath)
    {
        if (!vmPath.Contains("vben5", StringComparison.Ordinal) && !vmPath.Contains("vue3_admin_uniapp", StringComparison.Ordinal))
        {
            content = TrailingCommaBrace.Replace(content, "\n}");
            content = TrailingCommaIndentBrace.Replace(content, "\n  }");
        }
        if (CodegenNaming.CountOf(content, "dateFormatter") == 1)
        {
            content = CodegenNaming.RemoveLineContains(content, "dateFormatter");
        }
        if (CodegenNaming.CountOf(content, "this.refs") >= 1)
        {
            content = content.Replace("this.refs", "this.$refs", StringComparison.Ordinal);
        }
        foreach (var name in new[] { "getIntDictOptions", "getStrDictOptions", "getBoolDictOptions" })
        {
            if (CodegenNaming.CountOf(content, name) == 1)
            {
                content = content.Replace(name + ", ", "", StringComparison.Ordinal);
            }
        }
        if (CodegenNaming.CountOf(content, "DICT_TYPE.") == 0)
        {
            content = CodegenNaming.RemoveLineContains(content, "DICT_TYPE");
        }
        if (vmPath.Contains("vue3_admin_uniapp", StringComparison.Ordinal))
        {
            content = BlankLineSpaces.Replace(content, "");
            if (!content.EndsWith('\n'))
            {
                content += "\n";
            }
        }
        return content;
    }
}

/// <summary>模板上下文，对应 Java CodegenEngine#initBindingMap 用到的变量（单表、子表单独生成与主子表）。属性名即模板里的变量名。</summary>
internal sealed class CodegenContext
{
    public required CodegenGenTable Table { get; init; }

    public required IReadOnlyList<CodegenGenColumn> Columns { get; init; }

    public CodegenGenColumn? PrimaryColumn { get; private set; }

    public required string SimpleClassName { get; init; }

    public required string SimpleClassNameUnderlineCase { get; init; }

    public required string ClassNameVar { get; init; }

    public required string SimpleClassNameStrikeCase { get; init; }

    public required string PermissionPrefix { get; init; }

    public required string BaseURL { get; init; }

    public required string DbType { get; init; }

    /// <summary>sql 里的 <c>${table.parentMenuId}</c>：为 null 时 Velocity 原样输出引用文本。</summary>
    public required string ParentMenuId { get; init; }

    public required IReadOnlyList<CodegenGenFunction> Functions { get; init; }

    /// <summary>CodegenEngine#vue3FilePath：<c>yudao-ui-${sceneEnum.basePackage}-vue3/src/</c>。</summary>
    public string UiRoot => Table.Scene == CodegenBuilder.SceneApp ? "yudao-ui-app-" : "yudao-ui-admin-";

    public CodegenCsContext Cs { get; private set; } = null!;

    /// <summary>
    /// 主表模板（NORMAL、ERP、INNER）的各个子表上下文（按子表编号升序，对应 Java 的 subTables、subColumnsList 等）；子表上下文的
    /// <see cref="Master"/> 指向主表。子表只去掉模块名前缀得到类名，接口挂在主表路径下、用主表的权限。
    /// </summary>
    public IReadOnlyList<CodegenContext> Subs { get; private set; } = [];

    public bool HasSubs => Subs.Count > 0;

    public CodegenContext? Master { get; private set; }

    /// <summary>子表与主表关联的字段（subJoinColumnId）。</summary>
    public CodegenGenColumn? JoinColumn { get; private set; }

    /// <summary>关联字段的短横线写法（<c>list-by-</c>、<c>get-by-</c> 接口路径与 Vue 的组件参数）。</summary>
    public string JoinStrikeCase { get; private set; } = "";

    /// <summary>关联字段首字母大写（接口方法名里的 <c>StudentId</c>）。</summary>
    public string JoinName { get; private set; } = "";

    /// <summary>子表为一对多（subJoinMany，null 按 false）。</summary>
    public bool Many { get; private set; }

    /// <summary>子表在主表 SaveReqVO、TS 接口里的属性名（子类名首字母小写，一对多加 s）。</summary>
    public string FieldName { get; private set; } = "";

    public bool IsMaster { get; private set; }

    public bool IsTree => Table.TemplateType == CodegenBuilder.TemplateTree;

    public CodegenGenColumn? TreeParentColumn { get; private set; }

    public CodegenGenColumn? TreeNameColumn { get; private set; }

    public bool IsErp { get; private set; }

    public bool IsNormal { get; private set; }

    public bool IsInner { get; private set; }

    /// <summary>MASTER_NORMAL、MASTER_INNER：主表的新增、修改带上子表。</summary>
    public bool MergesSubs { get; private set; }

    /// <summary>有多选字段的新增、修改字段（子表表单要把历史数据的 null 归一化为空数组）。</summary>
    public bool HasCollectionFormColumn => Columns.Any(column => column.IsCollectionFormColumn);

    internal static CodegenContext Create(string dbType, CodegenTableDO table, IReadOnlyList<CodegenColumnDO> columns,
        IReadOnlyList<CodegenTableDO> subTables, IReadOnlyList<IReadOnlyList<CodegenColumnDO>> subColumns, CodegenContext? master = null)
    {
        var genColumns = new List<CodegenGenColumn>(columns.Count);
        foreach (var column in columns)
        {
            var c = new CodegenGenColumn(column);
            // Vue 模板对列表查询、列表展示与表单字段计算 $javaField.substring(0,1)，字段名为空串时 Java 抛
            // StringIndexOutOfBoundsException（Velocity MethodInvocationException），整次生成失败。子表字段：表单组件对新增、修改字段计算，
            // MASTER_ERP、MASTER_INNER 的列表组件对列表展示字段计算，MASTER_NORMAL 没有子表的列表组件
            var uses = master is null
                ? c.ListOperation || c.ListOperationResult || c.CreateOperation || c.UpdateOperation
                : c.CreateOperation || c.UpdateOperation
                    || (c.ListOperationResult && master.Table.TemplateType != CodegenBuilder.TemplateMasterNormal);
            if (c.JavaField.Length == 0 && uses)
            {
                throw new InvalidOperationException($"字段 {column.ColumnName} 的 Java 属性名为空，无法生成代码");
            }
            genColumns.Add(c);
        }
        // 去掉指定前缀，将 TestDictType 转换成 DictType（类名与模块名相同时保留；子表只去掉模块名前缀）
        var simpleClassName = master is null && CodegenNaming.EqualsIgnoreCase(table.ClassName, table.ModuleName)
            ? table.ClassName
            : CodegenNaming.RemovePrefix(table.ClassName, CodegenNaming.UpperFirst(table.ModuleName));
        var strikeCase = CodegenNaming.ToSymbolCase(simpleClassName, '-');
        string[] names = ["查询", "创建", "更新", "删除", "导出"];
        string[] ops = ["query", "create", "update", "delete", "export"];
        CodegenGenColumn? join = null;
        if (master is not null)
        {
            join = genColumns.FirstOrDefault(column => column.Id == table.SubJoinColumnId)
                ?? throw new InvalidOperationException($"子表 {table.TableName} 的关联字段不存在，无法生成代码");
            if (join.JavaField.Length == 0)
            {
                throw new InvalidOperationException($"子表 {table.TableName} 的关联字段的 Java 属性名为空，无法生成代码");
            }
        }
        var many = master is not null && table.SubJoinMany == true;
        var isMaster = master is null && CodegenBuilder.IsMasterTemplate(table.TemplateType);
        var ctx = new CodegenContext
        {
            Table = new CodegenGenTable(table.TableName, table.ModuleName, table.BusinessName, table.ClassName, table.ClassComment,
                table.Scene, table.TemplateType, table.FrontType),
            Columns = genColumns,
            DbType = dbType,
            ParentMenuId = table.ParentMenuId?.ToString(CultureInfo.InvariantCulture) ?? "${table.parentMenuId}",
            SimpleClassName = simpleClassName,
            ClassNameVar = CodegenNaming.LowerFirst(simpleClassName),
            SimpleClassNameUnderlineCase = CodegenNaming.ToSymbolCase(simpleClassName, '_'),
            SimpleClassNameStrikeCase = strikeCase,
            // 子表的接口挂在主表的 Controller 下，用主表的权限
            PermissionPrefix = master?.PermissionPrefix ?? table.ModuleName + ":" + strikeCase,
            BaseURL = master is null ? "/" + table.ModuleName + "/" + strikeCase : master.BaseURL + "/" + strikeCase,
            // sql.vm：importEnable=false 时没有「导入」按钮
            Functions = [.. names.Select((name, index) => new CodegenGenFunction(name, ops[index], index + 1))],
        };
        ctx.PrimaryColumn = genColumns.FirstOrDefault(column => column.PrimaryKey);
        if (ctx.IsTree)
        {
            ctx.TreeParentColumn = genColumns.FirstOrDefault(column => column.Id == table.TreeParentColumnId)
                ?? throw new InvalidOperationException("树表的父编号字段不存在");
            ctx.TreeNameColumn = genColumns.FirstOrDefault(column => column.Id == table.TreeNameColumnId)
                ?? throw new InvalidOperationException("树表的名称字段不存在");
        }
        ctx.Master = master;
        ctx.JoinColumn = join;
        ctx.JoinStrikeCase = join is null ? "" : CodegenNaming.ToSymbolCase(join.JavaField, '-');
        ctx.JoinName = join is null ? "" : CodegenNaming.UpperFirst(join.JavaField);
        ctx.Many = many;
        ctx.FieldName = CodegenNaming.LowerFirst(simpleClassName) + (many ? "s" : "");
        ctx.IsMaster = isMaster;
        ctx.IsErp = isMaster && table.TemplateType == CodegenBuilder.TemplateMasterErp;
        ctx.IsNormal = isMaster && table.TemplateType == CodegenBuilder.TemplateMasterNormal;
        ctx.IsInner = isMaster && table.TemplateType == CodegenBuilder.TemplateMasterInner;
        ctx.MergesSubs = ctx.IsNormal || ctx.IsInner;
        ctx.Cs = CodegenCsContext.Create(ctx);
        if (isMaster)
        {
            var subs = new List<CodegenContext>(subTables.Count);
            for (var index = 0; index < subTables.Count; index++)
            {
                var sub = Create(dbType, subTables[index], index < subColumns.Count ? subColumns[index] : [], [], [], ctx);
                subs.Add(sub);
            }
            ctx.Subs = subs;
            ctx.Cs.LinkSubs(subs, table.TemplateType);
        }
        return ctx;
    }
}

internal sealed record CodegenGenTable(string TableName, string ModuleName, string BusinessName, string ClassName, string ClassComment,
    int Scene, int TemplateType, int FrontType);

internal sealed record CodegenGenFunction(string Name, string Op, int Count);

/// <summary>字段与模板里由 CodegenHelper 计算的派生值。</summary>
internal sealed class CodegenGenColumn
{
    public CodegenGenColumn(CodegenColumnDO column)
    {
        Id = column.Id;
        ColumnName = column.ColumnName;
        ColumnComment = column.ColumnComment;
        JavaType = column.JavaType;
        JavaField = column.JavaField;
        DictType = column.DictType ?? "";
        HtmlType = column.HtmlType;
        ListOperationCondition = column.ListOperationCondition;
        PrimaryKey = column.PrimaryKey;
        Nullable = column.Nullable;
        CreateOperation = column.CreateOperation;
        UpdateOperation = column.UpdateOperation;
        ListOperation = column.ListOperation;
        ListOperationResult = column.ListOperationResult;
        // CodegenHelper#isCollection、isLongCollection、getCollectionTsType
        IsCollection = HtmlType == "checkbox" && JavaType is "String" or "Integer" or "Long";
        IsLongCollection = IsCollection && JavaType == "Long";
        IsCollectionFormColumn = IsCollection && (CreateOperation || UpdateOperation);
        CollectionTsType = JavaType == "String" ? "string[]" : IsLongCollection ? "(number | string)[]" : "number[]";
        // 模板里计算 $dictMethod 的分支
        DictMethod = IsLongCollection ? "getStrDictOptions"
            : JavaType is "Integer" or "Long" or "Byte" or "Short" ? "getIntDictOptions"
            : JavaType == "String" ? "getStrDictOptions"
            : JavaType == "Boolean" ? "getBoolDictOptions"
            : "getDictOptions";
        DictTypeUpper = CodegenNaming.ToUpper(DictType);
        JavaTypeLower = CodegenNaming.ToLower(JavaType);
        OptionalInTs = UpdateOperation && !PrimaryKey && !Nullable;
    }

    /// <summary>字段编号：主子表按它找子表的关联字段（subJoinColumnId）。</summary>
    public long Id { get; }

    public string ColumnName { get; }

    public string ColumnComment { get; }

    public string JavaType { get; }

    public string JavaField { get; }

    public string DictType { get; }

    public string HtmlType { get; }

    public string ListOperationCondition { get; }

    public bool PrimaryKey { get; }

    public bool Nullable { get; }

    public bool CreateOperation { get; }

    public bool UpdateOperation { get; }

    public bool ListOperation { get; }

    public bool ListOperationResult { get; }

    public bool IsCollection { get; }

    public bool IsLongCollection { get; }

    public bool IsCollectionFormColumn { get; }

    public string CollectionTsType { get; }

    public string DictMethod { get; }

    public string DictTypeUpper { get; }

    public string JavaTypeLower { get; }

    public bool OptionalInTs { get; }
}
