using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Mvc.ModelBinding.Metadata;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Framework.Web.Binding;

/// <summary>
/// 对应 Java <c>@RequestParam</c>：按 Servlet <c>request.getParameterValues</c> 取值（查询串在前、再接表单体；参数名
/// 完全不存在时回退读 <c>name[]</c>）。缺参时报「请求参数缺失:名称」，作为模型绑定错误先于权限判定返回。
/// </summary>
[AttributeUsage(AttributeTargets.Parameter)]
public sealed class RequestParamAttribute : ModelBinderAttribute
{
    public RequestParamAttribute(string name) : base(typeof(RequestParamBinder))
    {
        Name = name;
        BindingSource = BindingSource.Custom;
    }

    /// <summary>
    /// 参数缺失时是否报错（Java <c>required</c>，默认 true）。
    /// </summary>
    public bool Required { get; init; } = true;

    /// <summary>
    /// 缺省值（Java <c>defaultValue</c>）：string 在缺参与空串时取它；int / int? 的规则见 <see cref="RequestParamBinder"/>。
    /// </summary>
    public string? DefaultValue { get; init; }
}

/// <summary>
/// <see cref="RequestParamAttribute"/> 的绑定器，按参数类型套用 Spring 6.2 的转换规则：
/// <list type="bullet">
/// <item>string：多个值用 <c>,</c> 连接（String[] 转 String）；</item>
/// <item>long / long? / int / int?：取第一个值，去掉全部空白后为空视为 null（必填时报缺参）；失败时单值报原值，多值报逗号拼接后的整串；</item>
/// <item>bool?：StringToBooleanConverter，失败文案按 CustomBooleanEditor（Invalid boolean value [原值]）；multipart 里有同名文件部件时
/// 先取文件（RequestParamMethodArgumentResolver#resolveName），转不成 Boolean，报类型错误；</item>
/// <item><see cref="LongList"/>：单个值按 <c>,</c> 拆分、多个值逐个转换，空段为 null 成员，<c>ids=</c> 为空集合；</item>
/// <item><c>List&lt;string&gt;</c>：单个值按 <c>,</c> 拆分并按 String#trim 去空白，多个值原样。</item>
/// </list>
/// </summary>
internal sealed class RequestParamBinder : IModelBinder
{
    public async Task BindModelAsync(ModelBindingContext bindingContext)
    {
        var attribute = (bindingContext.ModelMetadata as DefaultModelMetadata)?.Attributes.ParameterAttributes?
            .OfType<RequestParamAttribute>().FirstOrDefault()
            ?? throw new InvalidOperationException($"参数 {bindingContext.FieldName} 缺少 [RequestParam]");
        var name = attribute.Name!;
        var values = await ServletParameters.GetAllAsync(bindingContext.HttpContext, name).ConfigureAwait(false);
        var files = (await ServletMultipart.GetAsync(bindingContext.HttpContext).ConfigureAwait(false))?.CountFiles(name) ?? 0;
        try
        {
            var type = Nullable.GetUnderlyingType(bindingContext.ModelType) ?? bindingContext.ModelType;
            if (files > 0 && type == typeof(bool))
            {
                throw FileToBoolean(name, files);
            }
            var model = Convert(bindingContext.ModelType, name, values, attribute);
            if (model is Missing)
            {
                if (attribute.Required)
                {
                    throw ServiceException.MissingParam(name);
                }
                model = null;
            }
            bindingContext.Result = ModelBindingResult.Success(model);
        }
        catch (ServiceException exception)
        {
            bindingContext.ModelState.TryAddModelException(name, exception);
            bindingContext.Result = ModelBindingResult.Failed();
        }
    }

    /// <summary>
    /// 文件部件转 Boolean：一个文件时 CustomBooleanEditor 返回的仍是文件，多个文件时是 ArrayList，转换服务没有对应的转换器
    /// （同 Rust <c>MultipartForm::optional_bool</c>，原值在 Spring 6.2 的消息里按 <c>[...]</c> 省略）。其它类型的参数没有对照，照旧取文本。
    /// </summary>
    private static ServiceException FileToBoolean(string name, int files)
    {
        if (files > 1)
        {
            return SpringConversion.ParamMismatch(name, "java.util.ArrayList", "java.lang.Boolean",
                "Failed to convert from type [java.util.ArrayList<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]");
        }
        return SpringConversion.ParamMismatch(name, MultipartFile.SpringType, "java.lang.Boolean",
            $"Cannot convert value of type '{MultipartFile.SpringType}' to required type 'java.lang.Boolean' for property '{name}': "
            + $"PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '{MultipartFile.SpringType}'");
    }

    /// <summary>参数缺失（或转换后为 null）的标记。</summary>
    private sealed class Missing
    {
        public static readonly Missing Value = new();
    }

    private static object? Convert(Type type, string name, IReadOnlyList<string> values, RequestParamAttribute attribute)
    {
        if (type == typeof(string))
        {
            if (attribute.DefaultValue is not null && (values.Count == 0 || (values.Count == 1 && values[0].Length == 0)))
            {
                return attribute.DefaultValue;
            }
            return values.Count == 0 ? Missing.Value : string.Join(",", values);
        }
        var underlying = Nullable.GetUnderlyingType(type) ?? type;
        if (underlying == typeof(int) && attribute.DefaultValue is { } defaultValue)
        {
            // Integer 参数带 defaultValue（Spring 6.2.19 实跑，同 Go web.Params.DefaultInt）：缺参、单个空白值、多个值且第一个是
            // 字面空串时取默认值；多个值且第一个只有空白时按逗号拼接后的整串报 String[] 类型错误；其余同不带默认值的转换
            if (values.Count == 0 || (values.Count == 1 && SpringConversion.TrimAllWhitespace(values[0]).Length == 0)
                || (values.Count > 1 && values[0].Length == 0))
            {
                values = [defaultValue];
            }
            else if (values.Count > 1 && SpringConversion.TrimAllWhitespace(values[0]).Length == 0)
            {
                throw SpringConversion.ParamMismatch(name, "java.lang.String[]", "java.lang.Integer",
                    SpringConversion.NumberError(SpringConversion.TrimAllWhitespace(string.Join(",", values))));
            }
        }
        if (values.Count == 0)
        {
            return Missing.Value;
        }
        if (underlying == typeof(long) || underlying == typeof(int))
        {
            var bits = underlying == typeof(long) ? 64 : 32;
            var javaType = bits == 64 ? "java.lang.Long" : "java.lang.Integer";
            if (!SpringConversion.TryConvertInteger(values[0], bits, out var value, out var trimmed))
            {
                throw values.Count == 1
                    ? SpringConversion.ParamMismatch(name, "java.lang.String", javaType, SpringConversion.NumberError(trimmed))
                    : SpringConversion.ParamMismatch(name, "java.lang.String[]", javaType,
                        SpringConversion.NumberError(SpringConversion.TrimAllWhitespace(string.Join(",", values))));
            }
            if (value is null)
            {
                return Missing.Value;
            }
            return bits == 64 ? value.Value : (object)(int)value.Value;
        }
        if (underlying == typeof(bool))
        {
            if (!SpringConversion.TryParseBoolean(values[0], out var value))
            {
                throw SpringConversion.ParamMismatch(name, values.Count == 1 ? "java.lang.String" : "java.lang.String[]",
                    "java.lang.Boolean", $"Invalid boolean value [{string.Join(",", values)}]");
            }
            return value is null ? Missing.Value : value.Value;
        }
        if (type == typeof(LongList))
        {
            return ToLongList(name, values);
        }
        if (type == typeof(List<string>) || type == typeof(IReadOnlyList<string>))
        {
            if (values.Count > 1)
            {
                return values.ToList();
            }
            return values[0].Length == 0 ? [] : values[0].Split(',').Select(StringUtils.Trim).ToList();
        }
        throw new NotSupportedException($"@RequestParam {name} 的类型 {type} 还没有对照 Spring 的转换规则");
    }

    private static LongList ToLongList(string name, IReadOnlyList<string> values)
    {
        IReadOnlyList<string> parts = values;
        var sourceType = "java.lang.String[]";
        if (values.Count == 1)
        {
            sourceType = "java.lang.String";
            // StringUtils.commaDelimitedListToStringArray 对空串返回零个成员
            parts = values[0].Length == 0 ? [] : values[0].Split(',');
        }
        var result = new List<long>(parts.Count);
        var nullAt = -1;
        foreach (var part in parts)
        {
            if (!SpringConversion.TryConvertInteger(part, 64, out var value, out _))
            {
                var failed = values.Count == 1 ? values[0] : part;
                throw SpringConversion.ParamMismatch(name, sourceType, "java.util.List",
                    SpringConversion.NumberError(SpringConversion.TrimAllWhitespace(failed)));
            }
            if (value is null)
            {
                if (nullAt < 0)
                {
                    nullAt = result.Count;
                }
                continue;
            }
            result.Add(value.Value);
        }
        return new LongList(result, nullAt);
    }
}

/// <summary>
/// Servlet 参数：查询串优先，再取 POST、PUT、PATCH、DELETE 的 application/x-www-form-urlencoded 表单体或任意方法的 multipart
/// 表单字段（见 <see cref="IsFormBody"/>）。JSON 体不算参数。multipart 按 Servlet/Tomcat 语义解析（<see cref="ServletMultipart"/>，
/// 解析失败时没有 multipart 字段），urlencoded 表单仍由 ASP.NET 的 ReadFormAsync 读取。
/// </summary>
public static class ServletParameters
{
    /// <summary>request.getParameter：第一个值，没有时为 null。</summary>
    public static async Task<string?> GetAsync(HttpContext context, string name)
    {
        var values = await ValuesAsync(context, name).ConfigureAwait(false);
        return values.Count > 0 ? values[0] : null;
    }

    /// <summary>
    /// request.getParameterValues（查询串在前、再接表单体）；<c>name</c> 完全不存在时回退读 <c>name[]</c>
    /// （Spring 6.2 RequestParamMethodArgumentResolver#resolveName）。
    /// </summary>
    public static async Task<IReadOnlyList<string>> GetAllAsync(HttpContext context, string name)
    {
        var values = await ValuesAsync(context, name).ConfigureAwait(false);
        return values.Count > 0 ? values : await ValuesAsync(context, name + "[]").ConfigureAwait(false);
    }

    /// <summary>
    /// 全部参数名：查询串在前，再接表单体参数。
    /// </summary>
    public static async Task<IReadOnlyList<string>> NamesAsync(HttpContext context)
    {
        var names = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var key in context.Request.Query.Keys)
        {
            if (seen.Add(key))
            {
                names.Add(key);
            }
        }
        if (await ServletMultipart.GetAsync(context).ConfigureAwait(false) is { } multipart)
        {
            // multipart 按 Tomcat 语义解析（解析失败时没有字段，只剩查询串）
            foreach (var key in multipart.Names)
            {
                if (seen.Add(key))
                {
                    names.Add(key);
                }
            }
        }
        else if (IsFormBody(context.Request))
        {
            var form = await context.Request.ReadFormAsync(context.RequestAborted).ConfigureAwait(false);
            foreach (var key in form.Keys)
            {
                if (seen.Add(key))
                {
                    names.Add(key);
                }
            }
        }
        return names;
    }

    /// <summary>
    /// 表单 POST（<c>application/x-www-form-urlencoded</c>）的 <c>@RequestBody String</c>：请求体已按参数表读走（Java 的
    /// ApiAccessLogFilter 先取参数），Spring 6.2 ServletServerHttpRequest#getBodyFromServletRequestParameters 按参数表（查询串在前）
    /// 重新拼成 <c>名=值&amp;…</c>，名与值按 URLEncoder 编码。不是表单 POST 时返回 null。
    /// </summary>
    public static async Task<string?> FormPostBodyAsync(HttpContext context)
    {
        var request = context.Request;
        if (!HttpMethods.IsPost(request.Method) || request.ContentType?.Contains("application/x-www-form-urlencoded", StringComparison.Ordinal) != true)
        {
            return null;
        }
        var builder = new System.Text.StringBuilder();
        foreach (var name in await NamesAsync(context).ConfigureAwait(false))
        {
            foreach (var value in await ValuesAsync(context, name).ConfigureAwait(false))
            {
                if (builder.Length > 0)
                {
                    builder.Append('&');
                }
                builder.Append(StringUtils.UrlEncode(name)).Append('=').Append(StringUtils.UrlEncode(value));
            }
        }
        return builder.ToString();
    }

    private static async Task<IReadOnlyList<string>> ValuesAsync(HttpContext context, string name)
    {
        var request = context.Request;
        var result = new List<string>();
        if (request.Query.TryGetValue(name, out var query))
        {
            result.AddRange(query.Select(item => item ?? ""));
        }
        if (await ServletMultipart.GetAsync(context).ConfigureAwait(false) is { } multipart)
        {
            result.AddRange(multipart.GetValues(name));
        }
        else if (IsFormBody(request))
        {
            var form = await request.ReadFormAsync(context.RequestAborted).ConfigureAwait(false);
            if (form.TryGetValue(name, out var values))
            {
                result.AddRange(values.Select(item => item ?? ""));
            }
        }
        return result;
    }

    /// <summary>
    /// 表单体算 Servlet 参数的情形（访问日志、错误日志取参数表用同一判断）：multipart 任意方法（StandardServletMultipartResolver）；
    /// application/x-www-form-urlencoded 在 POST（Tomcat parseBodyMethods）以及 PUT、PATCH、DELETE（Spring Boot 默认开启的
    /// FormContentFilter）。参数顺序同 FormContentRequestWrapper：查询串的值在前，再接表单体的值。
    /// POST 的 urlencoded 表单体由 Tomcat 解析，声明的长度超过 Connector maxPostSize（默认 2 MiB）时 Request#parseParameters
    /// 不读正文（记 POST_TOO_LARGE），参数只剩查询串。
    /// </summary>
    internal static bool IsFormBody(HttpRequest request)
    {
        if (!request.HasFormContentType)
        {
            return false;
        }
        var multipart = request.ContentType!.StartsWith("multipart/form-data", StringComparison.OrdinalIgnoreCase);
        var method = request.Method;
        if (!multipart && HttpMethods.IsPost(method))
        {
            return request.ContentLength is not > TomcatMaxPostSize;
        }
        return multipart || HttpMethods.IsPut(method) || HttpMethods.IsPatch(method) || HttpMethods.IsDelete(method);
    }

    /// <summary>Tomcat Connector maxPostSize 默认值 2 MiB。</summary>
    internal const long TomcatMaxPostSize = 2L * 1024 * 1024;
}
