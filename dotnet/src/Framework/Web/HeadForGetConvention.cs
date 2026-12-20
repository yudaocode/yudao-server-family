using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc.ActionConstraints;
using Microsoft.AspNetCore.Mvc.ApplicationModels;
using Microsoft.AspNetCore.Routing;

namespace Yudao.Framework.Web;

/// <summary>
/// GET 接口同时接受 HEAD：Spring <c>RequestMethodsRequestCondition</c> 让 GET 映射匹配 HEAD，处理器、权限码与租户规则相同，
/// 响应体由服务器丢弃（Kestrel 对 HEAD 不写响应体）。<c>@PermitAll</c> 不覆盖 HEAD，见 <see cref="Security.PermitAllAttribute"/>。
/// 访问日志的模块与操作名按 GET 处理器取，操作类型按请求方法推断为 OTHER（<see cref="ApiLog.ApiLogRoutes"/>）。
/// </summary>
internal sealed class HeadForGetConvention : IActionModelConvention
{
    public void Apply(ActionModel action)
    {
        foreach (var selector in action.Selectors)
        {
            for (var i = 0; i < selector.ActionConstraints.Count; i++)
            {
                if (selector.ActionConstraints[i] is HttpMethodActionConstraint constraint && NeedsHead(constraint.HttpMethods))
                {
                    selector.ActionConstraints[i] = new HttpMethodActionConstraint([.. constraint.HttpMethods, "HEAD"]);
                }
            }
            for (var i = 0; i < selector.EndpointMetadata.Count; i++)
            {
                if (selector.EndpointMetadata[i] is HttpMethodMetadata metadata && NeedsHead(metadata.HttpMethods))
                {
                    selector.EndpointMetadata[i] = new HttpMethodMetadata([.. metadata.HttpMethods, "HEAD"], metadata.AcceptCorsPreflight);
                }
            }
        }
    }

    private static bool NeedsHead(IEnumerable<string> methods)
    {
        var get = false;
        foreach (var method in methods)
        {
            if (HttpMethods.IsHead(method))
            {
                return false;
            }
            get |= HttpMethods.IsGet(method);
        }
        return get;
    }
}
