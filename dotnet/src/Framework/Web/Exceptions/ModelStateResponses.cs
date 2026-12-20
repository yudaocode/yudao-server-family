using System.Reflection;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;

namespace Yudao.Framework.Web.Exceptions;

/// <summary>
/// 替换 <see cref="ApiBehaviorOptions.InvalidModelStateResponseFactory"/>：返回 HTTP 200，code 为 400。
/// <list type="bullet">
/// <item>绑定阶段的业务异常（如「请求参数缺失:name」）原样返回。</item>
/// <item>校验失败返回「请求参数不正确:」加首个字段的文案；多个字段同时违规时按 Action 参数顺序、DTO 属性声明顺序取第一个
/// （Java 不保证顺序，见 dotnet/AGENTS.md「与 Java 的差异」）。</item>
/// </list>
/// </summary>
internal static class ModelStateResponses
{
    public static IActionResult Create(ActionContext context)
    {
        var (code, msg) = FirstError(context);
        return new ObjectResult(CommonResult.Error(code, msg)) { StatusCode = 200 };
    }

    private static (int Code, string Msg) FirstError(ActionContext context)
    {
        var modelState = context.ModelState;
        // 绑定阶段的业务异常优先：Spring 先绑定全部参数，绑定失败时不进入校验
        foreach (var entry in modelState.Values)
        {
            foreach (var error in entry.Errors)
            {
                if (error.Exception is ServiceException service)
                {
                    return (service.Code, service.Message);
                }
            }
        }
        foreach (var key in OrderedKeys(context))
        {
            if (modelState.TryGetValue(key, out var entry) && entry.Errors.Count > 0)
            {
                return Format(entry.Errors[0]);
            }
        }
        foreach (var entry in modelState.Values)
        {
            if (entry.Errors.Count > 0)
            {
                return Format(entry.Errors[0]);
            }
        }
        return (GlobalErrorCodes.BadRequest.Code, GlobalErrorCodes.BadRequest.Msg);
    }

    private static (int Code, string Msg) Format(ModelError error) =>
        error.Exception is ServiceException service
            ? (service.Code, service.Message)
            : (GlobalErrorCodes.BadRequest.Code, "请求参数不正确:" + error.ErrorMessage);

    /// <summary>
    /// 按 Action 参数顺序、复杂参数的属性声明顺序（元数据令牌序）列出 ModelState 的键。
    /// 复杂参数的键是属性名（[FromBody] 不带前缀），简单参数的键是参数名或绑定名。
    /// </summary>
    private static IEnumerable<string> OrderedKeys(ActionContext context)
    {
        foreach (var parameter in context.ActionDescriptor.Parameters)
        {
            var type = parameter.ParameterType;
            if (type == typeof(string) || type.IsPrimitive || Nullable.GetUnderlyingType(type) is not null)
            {
                yield return parameter.BindingInfo?.BinderModelName ?? parameter.Name;
                continue;
            }
            var properties = type.GetProperties(BindingFlags.Instance | BindingFlags.Public)
                .OrderBy(property => property.MetadataToken);
            foreach (var property in properties)
            {
                yield return property.Name;
            }
            if (parameter is ControllerParameterDescriptor)
            {
                yield return "";
            }
        }
    }
}
