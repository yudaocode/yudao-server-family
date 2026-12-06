using System.Collections;
using System.ComponentModel.DataAnnotations;
using System.Text.RegularExpressions;
using Yudao.Framework.Common;

namespace Yudao.Framework.Validation;

/// <summary>
/// Jakarta <c>@NotNull</c>：null 不通过。文案取自 Java VO 的注解。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class NotNullAttribute : ValidationAttribute
{
    public NotNullAttribute(string message) : base(message) { }

    public override bool IsValid(object? value) => value is not null;
}

/// <summary>
/// Jakarta <c>@NotEmpty</c>：null、空串、空集合不通过。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class NotEmptyAttribute : ValidationAttribute
{
    public NotEmptyAttribute(string message) : base(message) { }

    public override bool IsValid(object? value) => value switch
    {
        null => false,
        string text => text.Length > 0,
        ICollection collection => collection.Count > 0,
        _ => true,
    };
}

/// <summary>
/// Jakarta <c>@NotBlank</c>：null 或只含 Character.isWhitespace 字符的字符串不通过。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class NotBlankAttribute : ValidationAttribute
{
    public NotBlankAttribute(string message) : base(message) { }

    public override bool IsValid(object? value) => value is string text && JavaText.HasText(text);
}

/// <summary>
/// Hibernate <c>@Length(min, max)</c>：null 通过；按 Java String#length（UTF-16 码元）计数。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class LengthAttribute : ValidationAttribute
{
    public LengthAttribute(int min, int max, string message) : base(message)
    {
        Min = min;
        Max = max;
    }

    public int Min { get; }

    public int Max { get; }

    public override bool IsValid(object? value) => value is not string text || (text.Length >= Min && text.Length <= Max);
}

/// <summary>
/// Jakarta <c>@Pattern(regexp)</c>：null 通过；整串匹配（Java Matcher#matches）。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class PatternAttribute : ValidationAttribute
{
    private readonly Regex _regex;

    public PatternAttribute(string regexp, string message) : base(message)
    {
        _regex = new Regex(@"\A(?:" + regexp + @")\z", RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));
    }

    public override bool IsValid(object? value) => value is not string text || _regex.IsMatch(text);
}

/// <summary>
/// yudao <c>@InEnum</c>：null 通过；取值必须在列表里。文案按 Java InEnumValidator：「必须在指定范围 [a, b]」。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class InEnumAttribute : ValidationAttribute
{
    public InEnumAttribute(params int[] values) : base("必须在指定范围 [" + string.Join(", ", values) + "]")
    {
        Values = values;
    }

    public IReadOnlyList<int> Values { get; }

    public override bool IsValid(object? value) => value is null || (value is int number && Values.Contains(number));
}
