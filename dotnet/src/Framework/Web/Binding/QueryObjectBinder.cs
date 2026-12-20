using System.Globalization;
using System.Reflection;
using System.Text.Json;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Mvc.ModelBinding.Metadata;
using Microsoft.AspNetCore.Mvc.ModelBinding.Validation;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Framework.Web.Binding;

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
/// BigDecimal?、double?、float?（BigDecimal、Double、Float）与它们的数组 <c>int?[]</c> 等（代码生成 BETWEEN 的 <c>@DateTimeFormat Integer[]</c> 等）、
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
                var annotations = property.GetCustomAttribute<DateTimeFormatAttribute>(inherit: false)?.TypeAnnotations;
                var (present, value) = await ConvertAsync(bindingContext, property.PropertyType, name, annotations).ConfigureAwait(false);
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

    /// <param name="annotations">带 <see cref="DateTimeFormatAttribute"/> 时为错误文案里目标类型前的注解，否则为 null。</param>
    private static async Task<(bool Present, object? Value)> ConvertAsync(ModelBindingContext context, Type type, string name, string? annotations)
    {
        var http = context.HttpContext;
        if (type == typeof(DateTime?[]) || type == typeof(DateOnly?[]))
        {
            return await RangeAsync(http, name, type == typeof(DateOnly?[])).ConfigureAwait(false);
        }
        if (NumberKind.OfArray(type) is { } arrayKind)
        {
            var (plainValues, indexedValues) = await RangeParametersAsync(http, name).ConfigureAwait(false);
            var repeated = new Dictionary<string, IReadOnlyList<string>>(StringComparer.Ordinal);
            foreach (var (key, _) in indexedValues)
            {
                if (await ServletParameters.GetAllAsync(http, key).ConfigureAwait(false) is { Count: > 1 } all)
                {
                    repeated[key] = all;
                }
            }
            var range = BindNumberRange(name, plainValues, indexedValues, arrayKind, repeated);
            return range is null ? (false, null) : (true, arrayKind.MakeRange(range[0], range[1]));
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
            return (true, annotations is null ? ConvertScalar(name, values, LocalDateTime) : ConvertAnnotatedScalar(name, values, LocalDateTime, annotations));
        }
        if (NumberKind.OfScalar(type) is { } numberKind)
        {
            return (true, ConvertNumberScalar(name, values, numberKind));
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
        if (!StringUtils.HasText(text))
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
    /// 目标类型前带字段的注解（<paramref name="annotations"/>，按 Java 字段的声明顺序，以空格结尾）。
    /// </summary>
    internal static T? ConvertAnnotatedScalar<T>(string name, IReadOnlyList<string> values, TemporalKind<T> kind, string annotations)
        where T : struct
    {
        var text = values[0];
        if (!StringUtils.HasText(text))
        {
            return null;
        }
        if (kind.Annotated(text, out var value))
        {
            return value;
        }
        throw ServiceException.InvalidParam(
            $"Failed to convert property value of type '{(values.Count > 1 ? "java.lang.String[]" : "java.lang.String")}' to required type '{kind.JavaType}' for property '{name}'; "
            + $"Failed to convert from type [java.lang.String] to type [{annotations}{kind.JavaType}] for value [{text}]");
    }

    /// <summary>
    /// 时间范围（<c>LocalDateTime[]</c>、<c>LocalDate[]</c> + <c>@DateTimeFormat</c>），照 Spring 6.2 WebDataBinder 的实测行为：参数名按
    /// TreeMap 顺序处理，先整体设置 <c>name</c>（不存在时用 <c>name[]</c>），再逐个设置 <c>name[i]</c>（数组按下标自动扩容）。数组的每一项都要
    /// 转换成功，任一项失败即绑定错误（400）；下标为负、不是数字或不小于 256 时是 BeanWrapper 的非绑定异常（系统异常）。
    /// 过滤只用前两项（Mapper 的 betweenIfPresent 取 values[0]、values[1]），这里返回长度为 2 的数组，缺的为 null。
    /// </summary>
    private static async Task<(bool Present, object? Value)> RangeAsync(Microsoft.AspNetCore.Http.HttpContext http, string name, bool date)
    {
        var (plain, indexed) = await RangeParametersAsync(http, name).ConfigureAwait(false);
        object? range = date ? BindDateRange(name, plain, indexed) : BindTimeRange(name, plain, indexed);
        return range is null ? (false, null) : (true, range);
    }

    /// <summary>数组属性的参数：<c>name</c>（不存在时用 <c>name[]</c>）的全部值，与以 <c>name[</c> 开头的参数及其第一个值。</summary>
    private static async Task<(IReadOnlyList<string> Plain, List<KeyValuePair<string, string?>> Indexed)> RangeParametersAsync(
        Microsoft.AspNetCore.Http.HttpContext http, string name)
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
        return (plain, indexed);
    }

    internal delegate bool NumberParse(string trimmed, out object? value, out string error);

    /// <summary>
    /// 一种数值类型的转换（StringToNumberConverterFactory → NumberUtils.parseNumber，输入先去掉全部 Character.isWhitespace 空白）。
    /// <see cref="SplitSingle"/>：BETWEEN 数组只有一个值时是否按逗号拆开。代码生成的 BETWEEN 字段都带
    /// <c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c>，Spring 的 DateTimeFormatAnnotationFormatterFactory 也管 Long：
    /// <c>Long[]</c> 先按日期格式转换，失败后回退为把单个 String 整体当作一项（所以 <c>serial=1,5</c> 报错）；Integer、BigDecimal、Double、
    /// Float 不受注解影响，照 StringToArrayConverter 按逗号拆开并逐项 trim。符合日期格式的文本 Java 会转成 Long 毫秒，这里不支持（按数字报错）。
    /// </summary>
    internal sealed record NumberKind(string JavaType, bool SplitSingle, NumberParse Parse, Func<object?, object?, object> MakeRange)
    {
        public static readonly NumberKind Int32 = new("java.lang.Integer", true, ParseInt32, (a, b) => new int?[] { (int?)a, (int?)b });

        public static readonly NumberKind Int64 = new("java.lang.Long", false, ParseInt64, (a, b) => new long?[] { (long?)a, (long?)b });

        public static readonly NumberKind BigDecimal = new("java.math.BigDecimal", true, ParseBigDecimal, (a, b) => new BigDecimal?[] { (BigDecimal?)a, (BigDecimal?)b });

        public static readonly NumberKind Double = new("java.lang.Double", true, ParseDouble, (a, b) => new double?[] { (double?)a, (double?)b });

        public static readonly NumberKind Float = new("java.lang.Float", true, ParseFloat, (a, b) => new float?[] { (float?)a, (float?)b });

        public static NumberKind? OfScalar(Type type) =>
            type == typeof(int?) ? Int32 : type == typeof(long?) ? Int64 : type == typeof(BigDecimal?) ? BigDecimal
            : type == typeof(double?) ? Double : type == typeof(float?) ? Float : null;

        public static NumberKind? OfArray(Type type) =>
            type == typeof(int?[]) ? Int32 : type == typeof(long?[]) ? Int64 : type == typeof(BigDecimal?[]) ? BigDecimal
            : type == typeof(double?[]) ? Double : type == typeof(float?[]) ? Float : null;

        private static bool ParseInteger(string trimmed, int bits, out object? value, out string error)
        {
            var parsed = SpringConversion.ParseInteger(trimmed, bits);
            // 分开装箱：条件表达式会把 int 提升成 long，反射赋给 int? 属性时报类型不符
            value = parsed is null ? null : bits == 64 ? parsed.Value : (object)(int)parsed.Value;
            error = parsed is null ? SpringConversion.NumberError(trimmed) : "";
            return parsed is not null;
        }

        private static bool ParseInt32(string trimmed, out object? value, out string error) => ParseInteger(trimmed, 32, out value, out error);

        private static bool ParseInt64(string trimmed, out object? value, out string error) => ParseInteger(trimmed, 64, out value, out error);

        // 同 Java 没有范围限制：超出 .NET decimal 的值照常绑定，比较时由 Db/BigDecimalConditions 按精确值交给数据库
        private static bool ParseBigDecimal(string trimmed, out object? value, out string error)
        {
            var ok = SpringConversion.TryParseBigDecimal(trimmed, out var parsed, out error);
            value = ok ? parsed : null;
            return ok;
        }

        private static bool ParseDouble(string trimmed, out object? value, out string error)
        {
            var ok = SpringConversion.TryParseJavaFloating(trimmed, toFloat: false, out var parsed, out error);
            value = ok ? parsed : null;
            return ok;
        }

        private static bool ParseFloat(string trimmed, out object? value, out string error)
        {
            var ok = SpringConversion.TryParseJavaFloating(trimmed, toFloat: true, out var parsed, out error);
            value = ok ? (float)parsed : null;
            return ok;
        }
    }

    /// <summary>一个值的数值转换：去掉全部空白后为空得到 null。</summary>
    private static bool TryConvertNumber(NumberKind kind, string raw, out object? value, out string error)
    {
        var trimmed = SpringConversion.TrimAllWhitespace(raw);
        if (trimmed.Length == 0)
        {
            value = null;
            error = "";
            return true;
        }
        return kind.Parse(trimmed, out value, out error);
    }

    private static ServiceException NumberMismatch(string source, string target, string property, string error) =>
        ServiceException.InvalidParam(
            $"Failed to convert property value of type '{source}' to required type '{target}' for property '{property}'; {error}");

    /// <summary>
    /// 不带注解的数值标量（Integer、Long、BigDecimal、Double、Float），照 Spring 6.2 WebDataBinder 的实测（<c>numeric-query-java-probe.tsv</c>）：
    /// 一个值时去掉全部空白后为空得到 null，否则按类型转换；多个值时第一个是字面空串得到 null，否则转换第一个（只有空白也算失败），失败时回退为把
    /// 全部值用逗号连接后整体转换，报的是这个整串、来源类型为 <c>java.lang.String[]</c>。
    /// </summary>
    internal static object? ConvertNumberScalar(string name, IReadOnlyList<string> values, NumberKind kind)
    {
        if (values.Count == 1)
        {
            return TryConvertNumber(kind, values[0], out var value, out var error) ? value : throw NumberMismatch("java.lang.String", kind.JavaType, name, error);
        }
        if (values[0].Length == 0)
        {
            return null;
        }
        var first = SpringConversion.TrimAllWhitespace(values[0]);
        if (first.Length > 0 && kind.Parse(first, out var firstValue, out _))
        {
            return firstValue;
        }
        // 第一个值之后都有逗号，连接后的整串去掉空白也不会为空
        var joined = SpringConversion.TrimAllWhitespace(string.Join(",", values));
        if (kind.Parse(joined, out var joinedValue, out var joinedError))
        {
            return joinedValue;
        }
        throw NumberMismatch("java.lang.String[]", kind.JavaType, name, joinedError);
    }

    /// <summary>
    /// 数值 BETWEEN 数组（代码生成的 <c>@DateTimeFormat Integer[]</c> 等），绑定顺序与下标规则同时间范围（<see cref="BindRange{T}"/>）：
    /// 整体设置 <c>name</c> 时，一个值按 <see cref="NumberKind.SplitSingle"/> 拆开（逐项 String#trim），多个值逐项转换；空白项为 null；
    /// 任一项失败时回退为不拆开的逐项转换（单个 String 整体一项），报回退中第一个失败的值。<c>name[i]</c> 失败时报该下标的属性名与元素类型。
    /// 同一个 <c>name[i]</c> 出现多次（<paramref name="repeated"/> 里的全部值）时 Spring 按 String[] 转换元素，规则同不带注解的标量
    /// （<see cref="ConvertNumberScalar"/>：先转第一个，失败回退逗号连接的整串，来源类型 <c>java.lang.String[]</c>；e9d72ab 独立验收的
    /// Double[]、Float[] 与 Java 实跑对照）；Long 的元素受 <c>@DateTimeFormat</c> 影响，没有对照，仍只取第一个值。
    /// 返回前两项（Mapper 的 betweenIfPresent），都没有出现时为 null。
    /// </summary>
    internal static object?[]? BindNumberRange(string name, IReadOnlyList<string> plain, IEnumerable<KeyValuePair<string, string?>> indexed, NumberKind kind,
        IReadOnlyDictionary<string, IReadOnlyList<string>>? repeated = null)
    {
        var elements = new List<object?>();
        var present = false;
        if (plain.Count > 0)
        {
            present = true;
            var single = plain.Count == 1;
            IReadOnlyList<string> items = !single ? plain
                : !kind.SplitSingle ? plain
                : plain[0].Length == 0 ? []
                : plain[0].Split(',').Select(StringUtils.Trim).ToList();
            foreach (var item in items)
            {
                if (TryConvertNumber(kind, item, out var value, out _))
                {
                    elements.Add(value);
                    continue;
                }
                var fallback = single ? plain : items;
                var error = "";
                foreach (var text in fallback)
                {
                    if (!TryConvertNumber(kind, text, out _, out error))
                    {
                        break;
                    }
                }
                throw NumberMismatch(single ? "java.lang.String" : "java.lang.String[]", kind.JavaType + "[]", name, error);
            }
        }
        var prefix = name + "[";
        var indexedNames = indexed
            .Where(pair => pair.Key.Length > prefix.Length + 1 && pair.Key.StartsWith(prefix, StringComparison.Ordinal) && pair.Key.EndsWith(']'))
            .OrderBy(pair => pair.Key, StringComparer.Ordinal);
        foreach (var (key, text) in indexedNames)
        {
            var index = ParseIndex(key, prefix.Length);
            object? value = null;
            if (kind != NumberKind.Int64 && repeated is not null && repeated.TryGetValue(key, out var all) && all.Count > 1)
            {
                value = ConvertNumberScalar(key, all, kind);
            }
            else if (text is not null && !TryConvertNumber(kind, text, out value, out var error))
            {
                throw NumberMismatch("java.lang.String", kind.JavaType, key, error);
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
