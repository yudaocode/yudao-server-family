using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.AspNetCore.Mvc.ModelBinding;
using Microsoft.Extensions.DependencyInjection;
using Yudao.Framework.Web;

namespace Yudao.Framework.Protection;

/// <summary>
/// 限流、幂等两个过滤器特性共用的辅助：从 Action 的执行上下文取出 <see cref="KeyContext"/>，按类型取 Key 解析器。
/// </summary>
internal static class ProtectionFilterSupport
{
    /// <summary>
    /// 对应 Java 的 JoinPoint 加请求信息：方法签名，形参名与实参（[FromServices]、上传文件等特殊来源的实参置 null），当前登录用户与客户端 IP。
    /// </summary>
    public static KeyContext CreateKeyContext(ActionExecutingContext context)
    {
        var http = context.HttpContext;
        var user = http.GetLoginUser();
        var parameters = context.ActionDescriptor.Parameters;
        var names = new List<string>(parameters.Count);
        var args = new List<object?>(parameters.Count);
        foreach (var parameter in parameters)
        {
            names.Add(parameter.Name);
            var source = parameter.BindingInfo?.BindingSource;
            var skipped = source is not null
                && (source == BindingSource.Services || source == BindingSource.Special || source == BindingSource.FormFile);
            args.Add(!skipped && context.ActionArguments.TryGetValue(parameter.Name, out var value) ? value : null);
        }
        return new KeyContext
        {
            Method = MethodSignature(context),
            Args = args,
            ParameterNames = names,
            LoginUserId = user?.Id,
            LoginUserType = user?.UserType,
            ClientIp = http.GetClientIp(),
        };
    }

    /// <summary>
    /// 按 Key 解析器的类型取实例：DI 里注册了就用注册的，否则按构造函数创建。类型不是 <see cref="IKeyResolver"/> 时按系统异常。
    /// </summary>
    public static IKeyResolver ResolveKeyResolver(IServiceProvider services, Type resolverType)
    {
        if (!typeof(IKeyResolver).IsAssignableFrom(resolverType))
        {
            throw new InvalidOperationException($"KeyResolver 必须实现 IKeyResolver：{resolverType.FullName}");
        }
        return (IKeyResolver)(services.GetService(resolverType) ?? ActivatorUtilities.CreateInstance(services, resolverType));
    }

    /// <summary>
    /// 对应 <c>joinPoint.getSignature().toString()</c>：<c>控制器类型.方法(形参类型, ...)</c>，重载的 Action 互不相同。
    /// </summary>
    private static string MethodSignature(ActionExecutingContext context)
    {
        if (context.ActionDescriptor is ControllerActionDescriptor descriptor)
        {
            var parameterTypes = descriptor.MethodInfo.GetParameters().Select(parameter => parameter.ParameterType.FullName ?? parameter.ParameterType.Name);
            return $"{descriptor.ControllerTypeInfo.FullName}.{descriptor.MethodInfo.Name}({string.Join(", ", parameterTypes)})";
        }
        return context.ActionDescriptor.DisplayName ?? "";
    }
}
