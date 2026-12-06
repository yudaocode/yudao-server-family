using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.AspNetCore.Mvc.ModelBinding.Metadata;
using Yudao.Framework.Common;

namespace Yudao.Framework.Web;

/// <summary>
/// 对应 Java <c>@RequestParam</c>：按 Servlet <c>request.getParameter</c> 取值（先查询串、再取表单体；同名多个取第一个；
/// 空串也算有值）。缺参时报「请求参数缺失:名称」，作为模型绑定错误先于权限判定返回。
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
    /// 缺省值（Java <c>defaultValue</c>），设置后缺参与空串都取它。
    /// </summary>
    public string? DefaultValue { get; init; }
}

/// <summary>
/// <see cref="RequestParamAttribute"/> 的绑定器。目前支持 string，其它类型按 Spring 的转换规则对照后再加。
/// </summary>
internal sealed class RequestParamBinder : IModelBinder
{
    public async Task BindModelAsync(ModelBindingContext bindingContext)
    {
        var attribute = (bindingContext.ModelMetadata as DefaultModelMetadata)?.Attributes.ParameterAttributes?
            .OfType<RequestParamAttribute>().FirstOrDefault()
            ?? throw new InvalidOperationException($"参数 {bindingContext.FieldName} 缺少 [RequestParam]");
        var name = attribute.Name!;
        var value = await ServletParameters.GetAsync(bindingContext.HttpContext, name).ConfigureAwait(false);
        if (attribute.DefaultValue is not null && string.IsNullOrEmpty(value))
        {
            value = attribute.DefaultValue;
        }
        if (value is null)
        {
            if (attribute.Required)
            {
                bindingContext.ModelState.TryAddModelException(name, ServiceException.MissingParam(name));
                bindingContext.Result = ModelBindingResult.Failed();
                return;
            }
            bindingContext.Result = ModelBindingResult.Success(null);
            return;
        }
        if (bindingContext.ModelType != typeof(string))
        {
            throw new NotSupportedException($"@RequestParam {name} 的类型 {bindingContext.ModelType} 还没有对照 Spring 的转换规则");
        }
        bindingContext.Result = ModelBindingResult.Success(value);
    }
}

/// <summary>
/// Servlet 参数：查询串优先，再取 POST 的 application/x-www-form-urlencoded 表单体或任意方法的 multipart 表单字段。JSON 体不算参数。
/// </summary>
public static class ServletParameters
{
    public static async Task<string?> GetAsync(HttpContext context, string name)
    {
        var request = context.Request;
        if (request.Query.TryGetValue(name, out var query) && query.Count > 0)
        {
            return query[0];
        }
        if (IsFormBody(request))
        {
            var form = await request.ReadFormAsync(context.RequestAborted).ConfigureAwait(false);
            if (form.TryGetValue(name, out var values) && values.Count > 0)
            {
                return values[0];
            }
        }
        return null;
    }

    private static bool IsFormBody(HttpRequest request)
    {
        if (!request.HasFormContentType)
        {
            return false;
        }
        var multipart = request.ContentType!.StartsWith("multipart/form-data", StringComparison.OrdinalIgnoreCase);
        return multipart || HttpMethods.IsPost(request.Method);
    }
}
