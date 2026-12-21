using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.AspNetCore.Mvc.ModelBinding;

namespace Yudao.Framework.Web.Multipart;

/// <summary>
/// multipart 由 ServletMultipart 一次解析，ServletParameters 从缓存取值。禁止 MVC 在模型绑定前重复读流，
/// 普通 urlencoded 表单仍用原有取值器解析和报告错误。
/// </summary>
internal sealed class MultipartBindingFilter : IResourceFilter
{
    public void OnResourceExecuting(ResourceExecutingContext context)
    {
        if (ServletMultipart.IsMultipart(context.HttpContext.Request))
        {
            context.ValueProviderFactories.RemoveType<FormValueProviderFactory>();
            context.ValueProviderFactories.RemoveType<FormFileValueProviderFactory>();
            context.ValueProviderFactories.RemoveType<JQueryFormValueProviderFactory>();
        }
    }

    public void OnResourceExecuted(ResourceExecutedContext context) { }
}
