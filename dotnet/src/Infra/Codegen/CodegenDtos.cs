using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Validation;
using Yudao.Module.Infra.Dal;
using DataAnnotations = System.ComponentModel.DataAnnotations;

namespace Yudao.Module.Infra.Codegen;

public sealed class DatabaseTableRespVO
{
    public string Name { get; init; } = "";

    public string Comment { get; init; } = "";
}

public sealed class CodegenTablePageReqVO : PageParam
{
    public string? TableName { get; set; }

    public string? TableComment { get; set; }

    public string? ClassName { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }
}

public sealed class CodegenTableRespVO
{
    public long Id { get; init; }

    public int Scene { get; init; }

    public string TableName { get; init; } = "";

    public string TableComment { get; init; } = "";

    public string? Remark { get; init; }

    public string ModuleName { get; init; } = "";

    public string BusinessName { get; init; } = "";

    public string ClassName { get; init; } = "";

    public string ClassComment { get; init; } = "";

    public string? Author { get; init; }

    public int TemplateType { get; init; }

    public int FrontType { get; init; }

    public long? ParentMenuId { get; init; }

    public long? MasterTableId { get; init; }

    public long? SubJoinColumnId { get; init; }

    public bool? SubJoinMany { get; init; }

    public long? TreeParentColumnId { get; init; }

    public long? TreeNameColumnId { get; init; }

    public long DataSourceConfigId { get; init; }

    public DateTime CreateTime { get; init; }

    public DateTime UpdateTime { get; init; }

    internal static CodegenTableRespVO Of(CodegenTableDO row) => new()
    {
        Id = row.Id,
        Scene = row.Scene,
        TableName = row.TableName,
        TableComment = row.TableComment,
        Remark = row.Remark,
        ModuleName = row.ModuleName,
        BusinessName = row.BusinessName,
        ClassName = row.ClassName,
        ClassComment = row.ClassComment,
        Author = row.Author,
        TemplateType = row.TemplateType,
        FrontType = row.FrontType,
        ParentMenuId = row.ParentMenuId,
        MasterTableId = row.MasterTableId,
        SubJoinColumnId = row.SubJoinColumnId,
        SubJoinMany = row.SubJoinMany,
        TreeParentColumnId = row.TreeParentColumnId,
        TreeNameColumnId = row.TreeNameColumnId,
        DataSourceConfigId = row.DataSourceConfigId,
        CreateTime = row.CreateTime,
        UpdateTime = row.UpdateTime,
    };
}

public sealed class CodegenColumnRespVO
{
    public long Id { get; init; }

    public long TableId { get; init; }

    public string ColumnName { get; init; } = "";

    public string DataType { get; init; } = "";

    public string ColumnComment { get; init; } = "";

    public bool Nullable { get; init; }

    public bool PrimaryKey { get; init; }

    public int OrdinalPosition { get; init; }

    public string JavaType { get; init; } = "";

    public string JavaField { get; init; } = "";

    public string? DictType { get; init; }

    public string? Example { get; init; }

    public bool CreateOperation { get; init; }

    public bool UpdateOperation { get; init; }

    public bool ListOperation { get; init; }

    public string ListOperationCondition { get; init; } = "";

    public bool ListOperationResult { get; init; }

    public string HtmlType { get; init; } = "";

    public DateTime CreateTime { get; init; }

    internal static CodegenColumnRespVO Of(CodegenColumnDO row) => new()
    {
        Id = row.Id,
        TableId = row.TableId,
        ColumnName = row.ColumnName,
        DataType = row.DataType,
        ColumnComment = row.ColumnComment,
        Nullable = row.Nullable,
        PrimaryKey = row.PrimaryKey,
        OrdinalPosition = row.OrdinalPosition,
        JavaType = row.JavaType,
        JavaField = row.JavaField,
        DictType = row.DictType,
        Example = row.Example,
        CreateOperation = row.CreateOperation,
        UpdateOperation = row.UpdateOperation,
        ListOperation = row.ListOperation,
        ListOperationCondition = row.ListOperationCondition,
        ListOperationResult = row.ListOperationResult,
        HtmlType = row.HtmlType,
        CreateTime = row.CreateTime,
    };
}

public sealed class CodegenDetailRespVO
{
    /// <summary>表不存在时为 null（BeanUtils.toBean(null)）。</summary>
    public CodegenTableRespVO? Table { get; init; }

    public IReadOnlyList<CodegenColumnRespVO> Columns { get; init; } = [];
}

public sealed class CodegenPreviewRespVO
{
    public string FilePath { get; init; } = "";

    public string Code { get; init; } = "";
}

public sealed class CodegenCreateListReqVO
{
    [NotNull("数据源配置的编号不能为空")]
    public long? DataSourceConfigId { get; set; }

    [NotNull("表名数组不能为空")]
    public List<string>? TableNames { get; set; }
}

public sealed class CodegenUpdateReqVO
{
    [NotNull("表定义不能为空")]
    public CodegenTableSaveReqVO? Table { get; set; }

    /// <summary>JSON 里的 null 成员照收（Jackson），更新时跳过（BeanUtils.toBean 经 CollectionUtils.convertList 过滤 null）。</summary>
    [NotNull("字段定义不能为空")]
    public List<CodegenColumnSaveReqVO?>? Columns { get; set; }
}

public sealed class CodegenTableSaveReqVO : DataAnnotations.IValidatableObject
{
    public long? Id { get; set; }

    [NotNull("导入类型不能为空")]
    public int? Scene { get; set; }

    [NotNull("表名称不能为空")]
    public string? TableName { get; set; }

    [NotNull("表描述不能为空")]
    public string? TableComment { get; set; }

    public string? Remark { get; set; }

    [NotNull("模块名不能为空")]
    [Pattern("^[a-z][a-z0-9]*$", "模块名只能由小写字母和数字组成，且不能以数字开头")]
    public string? ModuleName { get; set; }

    [NotNull("业务名不能为空")]
    [Pattern("^[a-z][a-z0-9]*$", "业务名只能由小写字母和数字组成，且不能以数字开头")]
    public string? BusinessName { get; set; }

    [NotNull("类名称不能为空")]
    [Pattern("^[A-Z][A-Za-z0-9]*$", "类名称必须以大写字母开头，且只能由字母和数字组成")]
    public string? ClassName { get; set; }

    [NotNull("类描述不能为空")]
    public string? ClassComment { get; set; }

    [NotNull("作者不能为空")]
    public string? Author { get; set; }

    [NotNull("模板类型不能为空")]
    public int? TemplateType { get; set; }

    [NotNull("前端类型不能为空")]
    public int? FrontType { get; set; }

    public long? ParentMenuId { get; set; }

    public long? MasterTableId { get; set; }

    public long? SubJoinColumnId { get; set; }

    public bool? SubJoinMany { get; set; }

    public long? TreeParentColumnId { get; set; }

    public long? TreeNameColumnId { get; set; }

    /// <summary>
    /// @AssertTrue isParentMenuIdValid：管理后台场景必须选上级菜单。isSubValid、isTreeValid 把 Integer 与枚举对象比较，恒为通过，不校验。
    /// </summary>
    public IEnumerable<DataAnnotations.ValidationResult> Validate(DataAnnotations.ValidationContext validationContext)
    {
        if (Scene == CodegenBuilder.SceneAdmin && ParentMenuId is null)
        {
            yield return new DataAnnotations.ValidationResult("上级菜单不能为空，请前往 [修改生成配置 -> 生成信息] 界面，设置“上级菜单”字段",
                [nameof(ParentMenuId)]);
        }
    }
}

public sealed class CodegenColumnSaveReqVO
{
    public long? Id { get; set; }

    [NotNull("表编号不能为空")]
    public long? TableId { get; set; }

    [NotNull("字段名不能为空")]
    public string? ColumnName { get; set; }

    [NotNull("字段类型不能为空")]
    public string? DataType { get; set; }

    [NotNull("字段描述不能为空")]
    public string? ColumnComment { get; set; }

    [NotNull("是否允许为空不能为空")]
    public bool? Nullable { get; set; }

    [NotNull("是否主键不能为空")]
    public bool? PrimaryKey { get; set; }

    [NotNull("排序不能为空")]
    public int? OrdinalPosition { get; set; }

    [NotNull("Java 属性类型不能为空")]
    public string? JavaType { get; set; }

    [NotNull("Java 属性名不能为空")]
    public string? JavaField { get; set; }

    public string? DictType { get; set; }

    public string? Example { get; set; }

    [NotNull("是否为 Create 创建操作的字段不能为空")]
    public bool? CreateOperation { get; set; }

    [NotNull("是否为 Update 更新操作的字段不能为空")]
    public bool? UpdateOperation { get; set; }

    [NotNull("是否为 List 查询操作的字段不能为空")]
    public bool? ListOperation { get; set; }

    [NotNull("List 查询操作的条件类型不能为空")]
    public string? ListOperationCondition { get; set; }

    [NotNull("是否为 List 查询操作的返回字段不能为空")]
    public bool? ListOperationResult { get; set; }

    [NotNull("显示类型不能为空")]
    public string? HtmlType { get; set; }
}
