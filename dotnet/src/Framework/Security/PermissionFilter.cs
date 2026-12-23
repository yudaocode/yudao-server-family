using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Web;

namespace Yudao.Framework.Security;

/// <summary>
/// @PreAuthorize 的判定：Spring MVC 先解析、校验参数（400），再进方法拦截（403），所以排在 ModelStateInvalidFilter（-2000）之后。
/// 拒绝时直接给出 HTTP 200 加 code 403 的结果，不经过异常。正在切换租户访问时跳过权限码（TenantVisitContextInterceptor）。
/// </summary>
internal sealed partial class PermissionFilter(ISecurityBackend backend, ILogger<PermissionFilter> logger) : IAsyncActionFilter, IOrderedFilter
{
    public int Order => -1000;

    public async Task OnActionExecutionAsync(ActionExecutingContext context, ActionExecutionDelegate next)
    {
        var attribute = context.ActionDescriptor.EndpointMetadata.OfType<PreAuthorizeAttribute>().FirstOrDefault();
        if (attribute is not null && attribute.Permissions.Count > 0)
        {
            var httpContext = context.HttpContext;
            var state = RequestSecurityState.Of(httpContext);
            var user = state.User;
            if (user is null || state.TenantId is not { } tenantId)
            {
                context.Result = Forbidden();
                return;
            }
            if (!user.IsVisiting)
            {
                var granted = await backend.HasAnyPermissionsAsync(user, tenantId, attribute.Permissions, httpContext.RequestAborted)
                    .ConfigureAwait(false);
                if (!granted)
                {
                    LogDenied(logger, user.Id, httpContext.Request.Path.Value ?? "");
                    context.Result = Forbidden();
                    return;
                }
            }
        }
        if (context.ActionDescriptor.EndpointMetadata.OfType<PreAuthorizeScopeAttribute>().FirstOrDefault() is { } required)
        {
            var user = RequestSecurityState.Of(context.HttpContext).User;
            if (user is null || (!user.IsVisiting && !user.Scopes.Contains(required.Scope)))
            {
                context.Result = Forbidden();
                return;
            }
        }
        await next().ConfigureAwait(false);
    }

    private static ObjectResult Forbidden() =>
        new(CommonResult.Error(GlobalErrorCodes.Forbidden.Code, GlobalErrorCodes.Forbidden.Msg)) { StatusCode = 200 };

    [LoggerMessage(Level = LogLevel.Warning, Message = "没有该操作权限 userId={UserId} path={Path}")]
    private static partial void LogDenied(ILogger logger, long userId, string path);
}
