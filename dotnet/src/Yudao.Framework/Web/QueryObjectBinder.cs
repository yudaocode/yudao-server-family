using System.Globalization;
using System.Reflection;
using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Mvc.ModelBinding.Metadata;
using Microsoft.AspNetCore.Mvc.ModelBinding.Validation;
using Yudao.Framework.Common;
using Yudao.Framework.Web.Json;

namespace Yudao.Framework.Web;

/// <summary>
/// 对应 Spring MVC 把请求参数绑定到查询对象（没有注解的 VO 参数，<c>@ModelAttribute</c> 语义）：按属性的 camelCase 名取
/// Servlet 参数做类型转换，再按 <see cref="Validate"/> 决定是否做 DataAnnotations 校验（Java 参数带 <c>@Valid</c> /
/// <c>@Validated</c> 时为 true）。转换错误先于校验错误；多个属性转换失败时按参数名的字典序取第一个（Spring
/// ServletRequestParameterPropertyValues 用 TreeMap）。两者都作为模型绑定错误，先于权限判定返回。
/// </summary>
[AttributeUsage(AttributeTargets.Parameter)]
public sealed class FromQueryObjectAttribute : ModelBinderAttribute
{
    public FromQueryObjectAttribute() : base(typeof(QueryObjectBinder))
    {
        BindingSource = BindingSource.Custom;
    }

    /// <summary>接口参数是否带 <c>@Valid</c> / <c>@Validated</c>。</summary>
    public bool Validate { get; init; } = true;
}

/// <summary>
/// <see cref="FromQueryObjectAttribute"/> 的绑定器。支持的属性类型：string（多个值用 <c>,</c> 连接）、int?、long?、bool?、
/// <c>DateTime?[]</c>、<c>DateOnly?[]</c>（<c>LocalDateTime[]</c>、<c>LocalDate[]</c> + <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c>），
/// 不带注解的 <c>DateOnly?</c>、<c>DateTime?</c>（<c>LocalDate</c>、<c>LocalDateTime</c>，代码生成的非 BETWEEN 条件），以及带
/// <see cref="DateTimeFormatAttribute"/> 的 <c>DateTime?</c>。
/// 没有出现的参数保持属性初值（PageParam 的 1 / 10）。
/// </summary>
internal sealed class QueryObjectBinder : IModelBinder
{
    public async Task BindModelAsync(ModelBindingContext bindingContext)
    {
        var attribute = (bindingContext.ModelMetadata as DefaultModelMetadata)?.Attributes.ParameterAttributes?
            .OfType<FromQueryObjectAttribute>().FirstOrDefault() ?? new FromQueryObjectAttribute();
        var type = bindingContext.ModelType;
        var model = Activator.CreateInstance(type) ?? throw new InvalidOperationException($"无法创建 {type}");
        var errors = new SortedDictionary<string, ServiceException>(StringComparer.Ordinal);
        foreach (var property in type.GetProperties(BindingFlags.Instance | BindingFlags.Public).Where(item => item.CanWrite))
        {
            var name = JsonNamingPolicy.CamelCase.ConvertName(property.Name);
            try
            {
                var annotated = property.IsDefined(typeof(DateTimeFormatAttribute), inherit: false);
                var (present, value) = await ConvertAsync(bindingContext, property.PropertyType, name, annotated).ConfigureAwait(false);
                if (present)
                {
                    property.SetValue(model, value);
                }
            }
            catch (ServiceException exception)
            {
                errors.TryAdd(name, exception);
            }
        }
        if (errors.Count > 0)
        {
            var first = errors.First();
            bindingContext.ModelState.TryAddModelException(first.Key, first.Value);
            bindingContext.Result = ModelBindingResult.Failed();
            return;
        }
        if (!attribute.Validate)
        {
            bindingContext.ValidationState[model] = new ValidationStateEntry { SuppressValidation = true };
        }
        bindingContext.Result = ModelBindingResult.Success(model);
    }

    private static async Task<(bool Present, object? Value)> ConvertAsync(ModelBindingContext context, Type type, string name, bool annotated)
    {
        var http = context.HttpContext;
        if (type == typeof(DateTime?[]) || type == typeof(DateOnly?[]))
        {
            return await RangeAsync(http, name, type == typeof(DateOnly?[])).ConfigureAwait(false);
        }
        var values = await ServletParameters.GetAllAsync(http, name).ConfigureAwait(false);
        if (values.Count == 0)
        {
            return (false, null);
        }
        if (type == typeof(string))
        {
            return (true, string.Join(",", values));
        }
        if (type == typeof(DateOnly?))
        {
            return (true, ConvertScalar(name, values, LocalDate));
        }
        if (type == typeof(DateTime?))
        {
            return (true, annotated ? ConvertAnnotatedScalar(name, values, LocalDateTime) : ConvertScalar(name, values, LocalDateTime));
        }
        if (type == typeof(int?) || type == typeof(long?))
        {
            var bits = type == typeof(long?) ? 64 : 32;
            if (!SpringConversion.TryConvertInteger(values[0], bits, out var value, out var trimmed))
            {
                throw SpringConversion.PropertyMismatch(name, bits == 64 ? "java.lang.Long" : "java.lang.Integer", trimmed);
            }
            // 分开装箱：条件表达式会把 int 提升成 long，反射赋给 int? 属性时报类型不符
            object? boxed = value is null ? null : bits == 64 ? (object)value.Value : (object)(int)value.Value;
            return (true, boxed);
        }
        if (type == typeof(bool?))
        {
            if (!SpringConversion.TryParseBoolean(values[0], out var value))
            {
                throw ServiceException.InvalidParam(
                    $"Failed to convert property value of type 'java.lang.String' to required type 'java.lang.Boolean' for property '{name}'; Invalid boolean value [{values[0]}]");
            }
            return (true, value);
        }
        throw new NotSupportedException($"查询对象属性 {name} 的类型 {type} 还没有对照 Spring 的转换规则");
    }

    /// <summary>Spring DataBinder 默认的 autoGrowCollectionLimit：下标达到它时 BeanWrapper 报 InvalidPropertyException。</summary>
    private const int AutoGrowCollectionLimit = 256;

    internal delegate bool TryParse<T>(string text, out T value);

    /// <summary>
    /// 一种 java.time 类型的转换：<see cref="JavaType"/> 用于错误文案；<see cref="Annotated"/> 是带
    /// <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c> 的转换（Spring TemporalAccessorParser：先按格式，失败回退 ISO 的默认解析）；
    /// <see cref="Iso"/> 是不带注解的转换（默认的 FormatStyle.SHORT 本地化格式随区域变化，不对照，只认 ISO 回退）。都不 trim。
    /// </summary>
    internal sealed record TemporalKind<T>(string JavaType, TryParse<T> Annotated, TryParse<T> Iso)
        where T : struct;

    /// <summary>LocalDateTime：ISO 为 <c>LocalDateTime.parse</c>（ISO_LOCAL_DATE_TIME，T 不区分大小写，小数 0～9 位）。</summary>
    internal static readonly TemporalKind<DateTime> LocalDateTime = new("java.time.LocalDateTime", TryParseDateTime, JavaLocalDateConverter.TryParseIsoLocalDateTime);

    /// <summary>LocalDate：带注解按格式解析后取日期；ISO 为 <c>LocalDate.parse</c>（ISO_LOCAL_DATE，只有 yyyy-MM-dd）。</summary>
    internal static readonly TemporalKind<DateOnly> LocalDate = new("java.time.LocalDate", TryParseAnnotatedDate, TryParseIsoDate);

    /// <summary>
    /// 不带注解的 <c>LocalDate</c>、<c>LocalDateTime</c> 标量（照 Spring 6.2 WebDataBinder 的实测，nodejs
    /// <c>date-query-java-probe.tsv</c>、<c>datetime-query-java-probe.tsv</c>）：多个值时只转换第一个（ArrayToObjectConverter），
    /// 空白为 null，其余按 ISO 转换、不 trim；失败时文案的来源类型多值为 <c>java.lang.String[]</c>，报出的是第一个值。
    /// </summary>
    internal static T? ConvertScalar<T>(string name, IReadOnlyList<string> values, TemporalKind<T> kind)
        where T : struct
    {
        var text = values[0];
        if (!JavaText.HasText(text))
        {
            return null;
        }
        if (kind.Iso(text, out var value))
        {
            return value;
        }
        throw ServiceException.InvalidParam(
            $"Failed to convert property value of type '{(values.Count > 1 ? "java.lang.String[]" : "java.lang.String")}' to required type '{kind.JavaType}' for property '{name}'; "
            + $"Failed to convert from type [java.lang.String] to type [{kind.JavaType}] for value [{text}]");
    }

    /// <summary>
    /// 带 <see cref="DateTimeFormatAttribute"/> 的标量（<c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss") LocalDateTime</c>，如
    /// JobLogPageReqVO 的 beginTime、endTime），照 Spring 6.2 的实测（与 Go 同一份 <c>datetime_format_probe.tsv</c>）：多个值时只转换第一个，
    /// 按 Character.isWhitespace 判空白为 null（U+00A0、U+0085、U+FEFF 等不算空白，按格式错误），先按格式、失败回退 ISO，不 trim；失败时
    /// 目标类型带注解。
    /// </summary>
    internal static T? ConvertAnnotatedScalar<T>(string name, IReadOnlyList<string> values, TemporalKind<T> kind)
        where T : struct
    {
        var text = values[0];
        if (!JavaText.HasText(text))
        {
            return null;
        }
        if (kind.Annotated(text, out var value))
        {
            return value;
        }
        throw ServiceException.InvalidParam(
            $"Failed to convert property value of type '{(values.Count > 1 ? "java.lang.String[]" : "java.lang.String")}' to required type '{kind.JavaType}' for property '{name}'; "
            + $"Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat {kind.JavaType}] for value [{text}]");
    }

    /// <summary>
    /// 时间范围（<c>LocalDateTime[]</c>、<c>LocalDate[]</c> + <c>@DateTimeFormat</c>），照 Spring 6.2 WebDataBinder 的实测行为：参数名按
    /// TreeMap 顺序处理，先整体设置 <c>name</c>（不存在时用 <c>name[]</c>），再逐个设置 <c>name[i]</c>（数组按下标自动扩容）。数组的每一项都要
    /// 转换成功，任一项失败即绑定错误（400）；下标为负、不是数字或不小于 256 时是 BeanWrapper 的非绑定异常（系统异常）。
    /// 过滤只用前两项（Mapper 的 betweenIfPresent 取 values[0]、values[1]），这里返回长度为 2 的数组，缺的为 null。
    /// </summary>
    private static async Task<(bool Present, object? Value)> RangeAsync(Microsoft.AspNetCore.Http.HttpContext http, string name, bool date)
    {
        var plain = await ServletParameters.GetAllAsync(http, name).ConfigureAwait(false);
        var prefix = name + "[";
        var indexed = new List<KeyValuePair<string, string?>>();
        foreach (var key in await ServletParameters.NamesAsync(http).ConfigureAwait(false))
        {
            if (key.StartsWith(prefix, StringComparison.Ordinal))
            {
                indexed.Add(new(key, await ServletParameters.GetAsync(http, key).ConfigureAwait(false)));
            }
        }
        object? range = date ? BindDateRange(name, plain, indexed) : BindTimeRange(name, plain, indexed);
        return range is null ? (false, null) : (true, range);
    }

    /// <summary>
    /// <see cref="RangeAsync"/> 的转换部分（<c>LocalDateTime[]</c>）：<paramref name="plain"/> 是 <c>name</c>（或回退的 <c>name[]</c>）的全部值，
    /// <paramref name="indexed"/> 是以 <c>name[</c> 开头的参数及其第一个值。都没有时返回 null。
    /// </summary>
    internal static DateTime?[]? BindTimeRange(string name, IReadOnlyList<string> plain, IEnumerable<KeyValuePair<string, string?>> indexed) =>
        BindRange(name, plain, indexed, LocalDateTime);

    /// <summary>同 <see cref="BindTimeRange"/>，元素为 <c>LocalDate</c>：纯日期、带空格的时分秒可以，含 T 的日期时间报错。</summary>
    internal static DateOnly?[]? BindDateRange(string name, IReadOnlyList<string> plain, IEnumerable<KeyValuePair<string, string?>> indexed) =>
        BindRange(name, plain, indexed, LocalDate);

    private static T?[]? BindRange<T>(string name, IReadOnlyList<string> plain, IEnumerable<KeyValuePair<string, string?>> indexed, TemporalKind<T> kind)
        where T : struct
    {
        var elements = new List<T?>();
        var present = false;
        if (plain.Count > 0)
        {
            present = true;
            elements.AddRange(ConvertWholeArray(name, plain, kind));
        }
        var prefix = name + "[";
        var indexedNames = indexed
            .Where(pair => pair.Key.Length > prefix.Length + 1 && pair.Key.StartsWith(prefix, StringComparison.Ordinal) && pair.Key.EndsWith(']'))
            .OrderBy(pair => pair.Key, StringComparer.Ordinal);
        foreach (var (key, text) in indexedNames)
        {
            var index = ParseIndex(key, prefix.Length);
            T? value = null;
            if (!string.IsNullOrWhiteSpace(text))
            {
                if (!kind.Annotated(text, out var parsed))
                {
                    throw ServiceException.InvalidParam(
                        $"Failed to convert property value of type 'java.lang.String' to required type '{kind.JavaType}' for property '{key}'; "
                        + $"Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat {kind.JavaType}] for value [{text}]");
                }
                value = parsed;
            }
            while (elements.Count <= index)
            {
                elements.Add(null);
            }
            elements[index] = value;
            present = true;
        }
        return present ? [elements.ElementAtOrDefault(0), elements.ElementAtOrDefault(1)] : null;
    }

    /// <summary>
    /// 整体设置 <c>name</c>：只有一个值时是 String，按 <c>,</c> 拆开并逐项 trim（StringToArrayConverter）；多个值时是 String[]，逐项不 trim。
    /// 空白项为 null。带注解的转换失败后，Spring 的 TypeConverterDelegate 会改用不带注解的逐项转换（单个 String 整体作一项），
    /// 报出的是这次回退中第一个失败的值，目标类型也不带注解。
    /// </summary>
    private static List<T?> ConvertWholeArray<T>(string name, IReadOnlyList<string> values, TemporalKind<T> kind)
        where T : struct
    {
        var single = values.Count == 1;
        var items = single ? values[0].Split(',').Select(item => item.Trim()).ToList() : values.ToList();
        var result = new List<T?>(items.Count);
        foreach (var item in items)
        {
            if (string.IsNullOrWhiteSpace(item))
            {
                result.Add(null);
                continue;
            }
            if (!kind.Annotated(item, out var parsed))
            {
                var fallback = single ? values : items;
                var failed = fallback.FirstOrDefault(text => !string.IsNullOrWhiteSpace(text) && !kind.Iso(text, out _)) ?? item;
                throw ServiceException.InvalidParam(
                    $"Failed to convert property value of type '{(single ? "java.lang.String" : "java.lang.String[]")}' to required type '{kind.JavaType}[]' for property '{name}'; "
                    + $"Failed to convert from type [java.lang.String] to type [{kind.JavaType}] for value [{failed}]");
            }
            result.Add(parsed);
        }
        return result;
    }

    /// <summary>
    /// <c>name[i]</c> 的下标：去掉成对的单/双引号（PropertyAccessorUtils）后 Integer.parseInt，失败或越界都是 BeanWrapper 的非绑定异常。
    /// </summary>
    private static int ParseIndex(string key, int start)
    {
        var text = key[start..^1];
        if (text.Length >= 2 && (text[0] == '\'' || text[0] == '"') && text[^1] == text[0])
        {
            text = text[1..^1];
        }
        if (!int.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var index))
        {
            throw new InvalidOperationException($"For input string: \"{text}\"");
        }
        if (index < 0 || index >= AutoGrowCollectionLimit)
        {
            throw new InvalidOperationException($"Invalid array index in property path '{key}'");
        }
        return index;
    }

    private const string AnnotatedPattern = "yyyy-MM-dd HH:mm:ss";

    /// <summary>带 <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c> 的 LocalDateTime：先按格式，失败回退 ISO。不 trim。</summary>
    internal static bool TryParseDateTime(string text, out DateTime value) =>
        DateTime.TryParseExact(text, AnnotatedPattern, CultureInfo.InvariantCulture, DateTimeStyles.None, out value)
        || JavaLocalDateConverter.TryParseIsoLocalDateTime(text, out value);

    /// <summary>带同一注解的 LocalDate：按格式解析后取日期（LocalDate.from），失败回退 ISO 日期。</summary>
    private static bool TryParseAnnotatedDate(string text, out DateOnly value)
    {
        if (DateTime.TryParseExact(text, AnnotatedPattern, CultureInfo.InvariantCulture, DateTimeStyles.None, out var time))
        {
            value = DateOnly.FromDateTime(time);
            return true;
        }
        return TryParseIsoDate(text, out value);
    }

    /// <summary>ISO_LOCAL_DATE 的 4 位年份写法（Java 另接受 0000 与带符号的更宽年份，超出 .NET 范围）。</summary>
    private static bool TryParseIsoDate(string text, out DateOnly value) =>
        DateOnly.TryParseExact(text, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out value);
}
