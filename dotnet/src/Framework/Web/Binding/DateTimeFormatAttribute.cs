namespace Yudao.Framework.Web.Binding;

/// <summary>
/// 查询对象的 <c>DateTime?</c> 属性对应 Java 的 <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime</c>：
/// <see cref="FromQueryObjectAttribute"/> 先按该格式转换、失败回退 ISO，错误文案的目标类型带注解。没有该特性的 <c>DateTime?</c> 按不带注解的
/// LocalDateTime（只认 ISO）。数组属性（<c>DateTime?[]</c>、<c>DateOnly?[]</c>）固定按带注解处理，不需要该特性。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class DateTimeFormatAttribute : Attribute
{
    /// <summary>
    /// Java 字段上 <c>@Schema</c> 相对 <c>@DateTimeFormat</c> 的位置。Spring 的 TypeDescriptor 按字段的声明顺序列出注解，所以转换失败文案的目标类型
    /// 随 VO 而不同，如 JobLogPageReqVO 的 beginTime 先写 <c>@DateTimeFormat</c> 再写 <c>@Schema</c>。
    /// </summary>
    public JavaSchemaPosition Schema { get; set; }

    /// <summary>错误文案里目标类型前的注解，以空格结尾。</summary>
    internal string TypeAnnotations => Schema switch
    {
        JavaSchemaPosition.BeforeFormat => SchemaAnnotation + " " + FormatAnnotation + " ",
        JavaSchemaPosition.AfterFormat => FormatAnnotation + " " + SchemaAnnotation + " ",
        _ => FormatAnnotation + " ",
    };

    internal const string FormatAnnotation = "@org.springframework.format.annotation.DateTimeFormat";

    internal const string SchemaAnnotation = "@io.swagger.v3.oas.annotations.media.Schema";
}

/// <summary>Java 字段上 <c>@Schema</c> 的有无与位置（见 <see cref="DateTimeFormatAttribute.Schema"/>）。</summary>
public enum JavaSchemaPosition
{
    /// <summary>字段只有 <c>@DateTimeFormat</c>。</summary>
    None,

    /// <summary><c>@Schema</c> 写在 <c>@DateTimeFormat</c> 之前。</summary>
    BeforeFormat,

    /// <summary><c>@Schema</c> 写在 <c>@DateTimeFormat</c> 之后。</summary>
    AfterFormat,
}
