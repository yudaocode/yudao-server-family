using System.Collections;
using System.ComponentModel.DataAnnotations;
using System.Text.RegularExpressions;
using Yudao.Framework.Common.Util;

namespace Yudao.Framework.Common.Validation;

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
/// Jakarta <c>@NotBlank</c>：null 不通过；Hibernate Validator 8.0 NotBlankValidator 按 String#trim（去掉首尾 &lt;= U+0020）
/// 后为空不通过，全角空格等 Unicode 空白算有内容。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class NotBlankAttribute : ValidationAttribute
{
    public NotBlankAttribute(string message) : base(message) { }

    public override bool IsValid(object? value) => value is string text && StringUtils.Trim(text).Length > 0;
}

/// <summary>
/// Jakarta <c>@Min</c>：null 通过，数值不小于下限。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class MinAttribute : ValidationAttribute
{
    public MinAttribute(long value, string message) : base(message)
    {
        Value = value;
    }

    public long Value { get; }

    public override bool IsValid(object? value) => value is null || System.Convert.ToInt64(value, System.Globalization.CultureInfo.InvariantCulture) >= Value;
}

/// <summary>
/// Jakarta <c>@Max</c>：null 通过，数值不大于上限。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class MaxAttribute : ValidationAttribute
{
    public MaxAttribute(long value, string message) : base(message)
    {
        Value = value;
    }

    public long Value { get; }

    public override bool IsValid(object? value) => value is null || System.Convert.ToInt64(value, System.Globalization.CultureInfo.InvariantCulture) <= Value;
}

/// <summary>
/// Jakarta <c>@Size(min, max)</c>：null 通过；字符串按 Java String#length（UTF-16 码元）计数，集合按元素个数。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class SizeAttribute : ValidationAttribute
{
    public SizeAttribute(int min, int max, string message) : base(message)
    {
        Min = min;
        Max = max;
    }

    public int Min { get; }

    public int Max { get; }

    public override bool IsValid(object? value)
    {
        var length = value switch
        {
            null => -1,
            string text => text.Length,
            ICollection collection => collection.Count,
            _ => -1,
        };
        return length < 0 || (length >= Min && length <= Max);
    }
}

/// <summary>
/// Hibernate Validator 8.0 <c>@Email</c>（AbstractEmailValidator、DomainNameUtil#isValidEmailDomainAddress）：null 与空串通过；
/// 按最后一个 <c>@</c> 拆成本地部分（不超过 64 个 UTF-16 码元）与域名；域名不能以 <c>.</c> 结尾，转成 ASCII（Java IDN.toASCII，
/// 这里用 IdnMapping，国际化域名的边界情形可能不同）后不超过 255，各部分按原正则整串匹配（不区分大小写）。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class EmailAttribute : ValidationAttribute
{
    private const string LocalAtom = @"[a-z0-9!#$%&'*+/=?^_`{|}~\u0080-\uFFFF-]";
    private const string LocalQuoted = @"(?:[a-z0-9!#$%&'*.(),<>\[\]:;  @+/=?^_`{|}~\u0080-\uFFFF-]|\\\\|\\"")";
    private const string DomainChar = @"[a-z\u0080-\uFFFF0-9!#$%&'*+/=?^_`{|}~]";
    // Java 的 DOMAIN = DOMAIN_LABEL + "+(\\." + DOMAIN_LABEL + "+)*" 在标签末尾形成占有量词 CHARS++；
    // .NET 不支持占有量词，按等价的原子组 (?>CHARS+) 写
    private const string DomainLabel = "(?:" + DomainChar + "-*)*(?>" + DomainChar + "+)";
    private const string Domain = DomainLabel + @"(?:\." + DomainLabel + ")*";
    private const string IpDomain = @"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}";
    private const string Ipv6Domain = @"(?:(?:[0-9a-fA-F]{1,4}:){7,7}[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,7}:|(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F]{1,4}|(?:[0-9a-fA-F]{1,4}:){1,5}(?::[0-9a-fA-F]{1,4}){1,2}|(?:[0-9a-fA-F]{1,4}:){1,4}(?::[0-9a-fA-F]{1,4}){1,3}|(?:[0-9a-fA-F]{1,4}:){1,3}(?::[0-9a-fA-F]{1,4}){1,4}|(?:[0-9a-fA-F]{1,4}:){1,2}(?::[0-9a-fA-F]{1,4}){1,5}|[0-9a-fA-F]{1,4}:(?:(?::[0-9a-fA-F]{1,4}){1,6})|:(?:(?::[0-9a-fA-F]{1,4}){1,7}|:)|fe80:(?::[0-9a-fA-F]{0,4}){0,4}%[0-9a-zA-Z]{1,}|::(?:ffff(:0{1,4}){0,1}:){0,1}(?:(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])|(?:[0-9a-fA-F]{1,4}:){1,4}:(?:(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(?:25[0-5]|(?:2[0-4]|1{0,1}[0-9]){0,1}[0-9]))";

    private static readonly Regex LocalPattern = new(
        @"\A(?:" + LocalAtom + "+|\"" + LocalQuoted + "+\")(?:\\.(?:" + LocalAtom + "+|\"" + LocalQuoted + "+\"))*\\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));

    private static readonly Regex DomainPattern = new(
        @"\A(?:" + Domain + @"|\[" + IpDomain + @"\]|\[IPv6:" + Ipv6Domain + @"\])\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));

    public EmailAttribute(string message) : base(message) { }

    public override bool IsValid(object? value)
    {
        if (value is not string text || text.Length == 0)
        {
            return true;
        }
        var at = text.LastIndexOf('@');
        if (at < 0)
        {
            return false;
        }
        var local = text[..at];
        var domain = text[(at + 1)..];
        if (local.Length > 64 || !LocalPattern.IsMatch(local))
        {
            return false;
        }
        if (domain.EndsWith('.'))
        {
            return false;
        }
        string ascii;
        try
        {
            ascii = domain.Length == 0 ? domain : new System.Globalization.IdnMapping().GetAscii(domain);
        }
        catch (ArgumentException)
        {
            return false;
        }
        return ascii.Length <= 255 && DomainPattern.IsMatch(domain);
    }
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
/// yudao <c>@Mobile</c>（MobileValidator → ValidationUtils#isMobile）：null 与空串通过，否则按中国大陆手机号整串匹配。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class MobileAttribute : ValidationAttribute
{
    private static readonly Regex MobilePattern = new(
        @"\A(?:(?:\+|00)86)?1(?:(?:3[0-9])|(?:4[0,1,4-9])|(?:5[0-3,5-9])|(?:6[2,5-7])|(?:7[0-8])|(?:8[0-9])|(?:9[0-3,5-9]))[0-9]{8}\z",
        RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));

    public MobileAttribute() : base("手机号格式不正确") { }

    /// <summary>Java 的 <c>\d</c> 只匹配 ASCII 数字，这里写成 <c>[0-9]</c>（.NET 的 <c>\d</c> 含全部 Unicode 数字）。</summary>
    public override bool IsValid(object? value) => value is not string text || text.Length == 0 || MobilePattern.IsMatch(text);
}

/// <summary>
/// Hibernate <c>@URL</c>（URLValidator）：null 与空串通过，否则须能按 <c>new java.net.URL(spec)</c> 解析，见 <see cref="UrlSpec"/>。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class UrlAttribute : ValidationAttribute
{
    public UrlAttribute(string message) : base(message) { }

    public override bool IsValid(object? value) => value is not string text || text.Length == 0 || UrlSpec.CanParse(text);
}

/// <summary>
/// yudao <c>@InEnum</c>：null 通过；取值必须在列表里。文案按 Java InEnumValidator：默认「必须在指定范围 {value}」，
/// <c>{value}</c> 换成 List#toString（<c>[a, b]</c>）。
/// </summary>
[AttributeUsage(AttributeTargets.Property)]
public sealed class InEnumAttribute : ValidationAttribute
{
    public InEnumAttribute(params int[] values) : this("必须在指定范围 {value}", values)
    {
    }

    /// <summary>自定义文案（VO 注解的 message），其中的 <c>{value}</c> 换成取值列表。</summary>
    public InEnumAttribute(string message, params int[] values) : base(message.Replace("{value}", "[" + string.Join(", ", values) + "]", StringComparison.Ordinal))
    {
        Values = values;
    }

    public IReadOnlyList<int> Values { get; }

    public override bool IsValid(object? value) => value is null || (value is int number && Values.Contains(number));
}
