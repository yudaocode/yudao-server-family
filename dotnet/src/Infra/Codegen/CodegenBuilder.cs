using Yudao.Module.Infra.Codegen.Meta;
using Yudao.Module.Infra.Dal;

namespace Yudao.Module.Infra.Codegen;

/// <summary>
/// 表、字段定义的默认值，对应 Java CodegenBuilder 与 CodegenTemplateTypeEnum、CodegenSceneEnum、CodegenFrontTypeEnum（同 Go builder.go）。
/// </summary>
internal static class CodegenBuilder
{
    public const int TemplateOne = 1;
    public const int TemplateTree = 2;
    public const int TemplateMasterNormal = 10;
    public const int TemplateMasterErp = 11;
    public const int TemplateMasterInner = 12;
    public const int TemplateSub = 15;

    public const int SceneAdmin = 1;
    public const int SceneApp = 2;

    /// <summary>yudao.codegen.front-type：新导入表的前端类型（20 Vue3 Element Plus）。</summary>
    public const int FrontTypeVue3ElementPlus = 20;
    public const int FrontTypeVue3Vben2AntdSchema = 30;

    /// <summary>CodegenBuilder.BASE_DO_FIELDS：BaseDO 与租户的字段。</summary>
    public static readonly IReadOnlySet<string> BaseDOFields =
        new HashSet<string>(StringComparer.Ordinal) { "createTime", "updateTime", "creator", "updater", "deleted", "tenantId" };

    public static bool IsMasterTemplate(int templateType) =>
        templateType is TemplateMasterNormal or TemplateMasterErp or TemplateMasterInner;

    /// <summary>
    /// CodegenBuilder#buildTable + initTableDefault：以 system_dict_type 为例，模块 system、业务 dicttype、类名 DictType；类描述去掉英文引号与末尾的「表」。
    /// </summary>
    public static CodegenTableDO BuildTable(DbTableInfo table)
    {
        var name = CodegenNaming.ToLower(table.Name);
        var after = CodegenNaming.SubAfter(name, "_");
        return new CodegenTableDO
        {
            TableName = table.Name,
            TableComment = table.Comment,
            ModuleName = CodegenNaming.SubBefore(name, "_"),
            BusinessName = CodegenNaming.ToLower(CodegenNaming.ToCamelCase(after)),
            ClassName = CodegenNaming.UpperFirst(CodegenNaming.ToCamelCase(after)),
            ClassComment = CodegenNaming.RemoveSuffixIgnoreCase(CodegenNaming.SanitizeComment(table.Comment), "表"),
            TemplateType = TemplateOne,
        };
    }

    /// <summary>CodegenBuilder#buildColumns：排序从 1 开始，Byte 改为 Integer，dictType 不推导（取列默认值 ''）。</summary>
    public static List<CodegenColumnDO> BuildColumns(long tableId, IReadOnlyList<DbField> fields)
    {
        var columns = new List<CodegenColumnDO>(fields.Count);
        for (var i = 0; i < fields.Count; i++)
        {
            var field = fields[i];
            var javaType = field.JavaType == "Byte" ? "Integer" : field.JavaType;
            var javaField = field.PropertyName;
            var primaryKey = field.KeyFlag;
            var inBase = BaseDOFields.Contains(javaField);
            // CREATE_EXCLUDE = {id} ∪ BASE；UPDATE_EXCLUDE = BASE；LIST_EXCLUDE = {id} ∪ BASE − {createTime}；LIST_RESULT_EXCLUDE = BASE − {createTime}
            var inListExclude = javaField == "id" || (inBase && javaField != "createTime");
            var condition = CodegenNaming.EndsWithIgnoreCase(javaField, "name") ? "LIKE"
                : CodegenNaming.EndsWithIgnoreCase(javaField, "time") || CodegenNaming.EndsWithIgnoreCase(javaField, "date") ? "BETWEEN"
                : "=";
            columns.Add(new CodegenColumnDO
            {
                TableId = tableId,
                ColumnName = field.Name,
                DataType = field.JdbcType,
                ColumnComment = CodegenNaming.SanitizeComment(field.Comment),
                Nullable = field.Nullable,
                PrimaryKey = primaryKey,
                OrdinalPosition = i + 1,
                JavaType = javaType,
                JavaField = javaField,
                DictType = "",
                Example = Example(javaField, field.Name),
                CreateOperation = !(javaField == "id" || inBase) && !primaryKey,
                UpdateOperation = !inBase || primaryKey,
                ListOperation = !inListExclude && !primaryKey,
                ListOperationCondition = condition,
                ListOperationResult = !(inBase && javaField != "createTime"),
                HtmlType = HtmlTypeOf(javaField, javaType),
            });
        }
        return columns;
    }

    /// <summary>CodegenBuilder.COLUMN_HTML_TYPE_MAPPINGS：按属性名后缀（忽略大小写，后缀互不重叠）。</summary>
    private static readonly (string Suffix, string HtmlType)[] HtmlTypeMappings =
    [
        ("status", "radio"), ("sex", "radio"), ("type", "select"), ("image", "imageUpload"), ("file", "fileUpload"),
        ("content", "editor"), ("description", "editor"), ("demo", "editor"), ("time", "datetime"), ("date", "datetime"),
    ];

    /// <summary>CodegenBuilder#processColumnUI：先按属性名后缀，Boolean 改为 radio，LocalDateTime 改为 datetime，兜底 input。</summary>
    internal static string HtmlTypeOf(string javaField, string javaType)
    {
        if (javaType == "Boolean")
        {
            return "radio";
        }
        if (javaType == "LocalDateTime")
        {
            return "datetime";
        }
        foreach (var (suffix, htmlType) in HtmlTypeMappings)
        {
            if (CodegenNaming.EndsWithIgnoreCase(javaField, suffix))
            {
                return htmlType;
            }
        }
        return "input";
    }

    /// <summary>CodegenBuilder#processColumnExample：按属性名、列名后缀给出随机示例值，都不满足时为 null。</summary>
    internal static string? Example(string javaField, string columnName)
    {
        static bool EndsWith(string text, params string[] suffixes) => suffixes.Any(suffix => CodegenNaming.EndsWithIgnoreCase(text, suffix));
#pragma warning disable CA5394 // 示例值只用于展示，不涉及安全
        static string Pick(params string[] values) => values[Random.Shared.Next(values.Length)];
        if (EndsWith(javaField, "id", "price", "count"))
        {
            // hutool randomInt(1, Short.MAX_VALUE)：[1, 32767)
            return Random.Shared.Next(1, short.MaxValue).ToString(System.Globalization.CultureInfo.InvariantCulture);
        }
#pragma warning restore CA5394
        if (EndsWith(javaField, "name"))
        {
            return Pick("张三", "李四", "王五", "赵六", "芋艿");
        }
        if (EndsWith(javaField, "status", "type"))
        {
            return Pick("1", "2");
        }
        if (EndsWith(columnName, "url"))
        {
            return "https://www.iocoder.cn";
        }
        if (EndsWith(columnName, "reason"))
        {
            return Pick("不喜欢", "不对", "不好", "不香");
        }
        if (EndsWith(columnName, "description", "memo", "remark"))
        {
            return Pick("你猜", "随便", "你说的对");
        }
        return null;
    }
}
