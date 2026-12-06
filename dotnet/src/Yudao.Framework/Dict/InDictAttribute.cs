using System.ComponentModel.DataAnnotations;
using System.Globalization;

namespace Yudao.Framework.Dict;

/// <summary>
/// 字典数据的取值列表，对应 Java DictFrameworkUtils#getDictDataValueList（DictDataApi#getDictDataValueList）。由 System 模块实现并注册。
/// Bean Validation 是同步的，所以这里是同步查询。
/// </summary>
public interface IDictDataValueSource
{
    /// <summary>该字典类型的全部字典数据的值（不看状态），按 sort 稳定排序。</summary>
    IReadOnlyList<string> GetDictDataValueList(string dictType);
}

/// <summary>
/// yudao <c>@InDict(type)</c>（InDictValidator）：null 通过；取值的 toString 与某个字典值忽略大小写相等时通过。不通过时文案默认
/// 「必须在指定范围 {value}」，<c>{value}</c> 换成字典值列表的 List#toString（<c>[a, b]</c>）。
/// 与其它约束一样在参数校验阶段执行（先于权限判定）。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class InDictAttribute : ValidationAttribute
{
    private const string DefaultMessage = "必须在指定范围 {value}";

    public InDictAttribute(string type) : base(DefaultMessage)
    {
        Type = type;
    }

    public string Type { get; }

    public override bool RequiresValidationContext => true;

    protected override ValidationResult? IsValid(object? value, ValidationContext validationContext)
    {
        if (value is null)
        {
            return ValidationResult.Success;
        }
        var source = validationContext.GetService(typeof(IDictDataValueSource)) as IDictDataValueSource
            ?? throw new InvalidOperationException("没有注册 IDictDataValueSource");
        var values = source.GetDictDataValueList(Type);
        var text = Convert.ToString(value, CultureInfo.InvariantCulture) ?? "";
        if (values.Any(item => string.Equals(item, text, StringComparison.OrdinalIgnoreCase)))
        {
            return ValidationResult.Success;
        }
        var message = DefaultMessage.Replace("{value}", "[" + string.Join(", ", values) + "]", StringComparison.Ordinal);
        return new ValidationResult(message, validationContext.MemberName is { } member ? [member] : null);
    }
}
