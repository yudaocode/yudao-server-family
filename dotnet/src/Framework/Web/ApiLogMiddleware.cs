using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Security;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Json;
using Yudao.Framework.Web.Multipart;

namespace Yudao.Framework.Web;

/// <summary>
/// 一次请求里访问日志与错误日志用到的请求属性（Java 的 request attribute）。
/// </summary>
internal sealed class ApiLogState
{
    private static readonly object Key = new();

    /// <summary>缓存的 JSON 请求体（CacheRequestBodyFilter），非 JSON 请求或超出上限时为 null。</summary>
    public byte[]? Body { get; set; }

    /// <summary>已过了过滤器阶段、进入 DispatcherServlet：之后经统一响应写出的结果才记下结果码。</summary>
    public bool InDispatcher { get; private set; }

    /// <summary>匹配到的处理器（ApiAccessLogInterceptor 设置的 HANDLER_METHOD）；没有匹配到或还在过滤器阶段时为 null。</summary>
    public ApiLogRoute? Route { get; private set; }

    /// <summary>经统一响应写出的 CommonResult 的结果码（GlobalResponseBodyHandler 设置的 common_result）。</summary>
    public (int Code, string Msg)? Result { get; set; }

    public static ApiLogState? Of(HttpContext context) =>
        context.Items.TryGetValue(Key, out var value) ? value as ApiLogState : null;

    public static ApiLogState Create(HttpContext context)
    {
        var state = new ApiLogState();
        context.Items[Key] = state;
        return state;
    }

    /// <summary>
    /// 进入 DispatcherServlet：之后的异常由 GlobalExceptionHandler 处理、结果码记入访问日志。匹配到业务端点时带上路由元数据
    /// （不在 Java 路由表里的按端点元数据）；未匹配的路由（404、405）没有处理器。
    /// </summary>
    public static void EnterDispatcher(HttpContext context, RouteEndpoint? endpoint)
    {
        if (Of(context) is not { } state)
        {
            return;
        }
        state.InDispatcher = true;
        if (endpoint is not null)
        {
            state.Route = ApiLogRoutes.Lookup(context.Request.Method, RouteMatching.Pattern(endpoint)) ?? ApiLogRoutes.FromMetadata(endpoint.Metadata);
        }
    }

    /// <summary>统一响应写出 CommonResult 时记下结果码（只在进入 DispatcherServlet 之后）。</summary>
    public static void RecordResult(HttpContext context, int code, string msg)
    {
        if (Of(context) is { InDispatcher: true } state)
        {
            state.Result = (code, msg);
        }
    }

    /// <summary>
    /// 日志请求参数在默认敏感键之外再删的键：匹配到处理器后用其 sanitizeKeys（已合入有意多删的键）；还没有处理器时只取有意多删的键。
    /// </summary>
    public string[]? SanitizeKeys(HttpContext context) =>
        Route is not null
            ? Route.SanitizeKeys
            : ApiLogRoutes.FamilySanitizeKeys(context.Request.Method,
                RouteMatching.ExactEndpoint(context) is { } endpoint ? RouteMatching.Pattern(endpoint) : null,
                context.Request.Path.Value ?? "");
}

/// <summary>
/// API 访问日志，对应 Java CacheRequestBodyFilter 与 ApiAccessLogFilter（在 TenantContextWebFilter 里层、Spring Security 外层）：
/// 放在 CORS 之后、异常处理之前；缓存 JSON 请求体（Content-Type 以 application/json 开头，不区分大小写）供两种日志读取，
/// /admin-api、/app-api 下的请求在进入之前取参数表，结束后异步写访问日志。没有注册 <see cref="ApiLogDispatcher"/> 时不记录。
/// </summary>
internal sealed partial class ApiLogMiddleware(RequestDelegate next, ILogger<ApiLogMiddleware> logger)
{
    public async Task InvokeAsync(HttpContext context)
    {
        var dispatcher = context.RequestServices.GetService<ApiLogDispatcher>();
        if (dispatcher is null)
        {
            await next(context).ConfigureAwait(false);
            return;
        }
        var clock = context.RequestServices.GetRequiredService<AppClock>();
        var begin = clock.Now();
        var state = ApiLogState.Create(context);
        if (context.Request.ContentType is { } contentType && contentType.StartsWith("application/json", StringComparison.OrdinalIgnoreCase))
        {
            state.Body = await CacheBodyAsync(context.Request, context.RequestAborted).ConfigureAwait(false);
        }
        var path = context.Request.Path.Value ?? "";
        if (!dispatcher.AccessLogEnable || !(path.StartsWith("/admin-api", StringComparison.Ordinal) || path.StartsWith("/app-api", StringComparison.Ordinal)))
        {
            await next(context).ConfigureAwait(false);
            return;
        }
        // 提前取参数，避免之后的处理改动（ApiAccessLogFilter#doFilterInternal）；采集失败只记应用日志，参数表按空处理，不影响请求
        ParamMap parameters;
        try
        {
            parameters = await ApiLogRequests.ParamMapAsync(context).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 日志采集失败不影响请求
        catch (Exception exception) when (exception is not OperationCanceledException)
#pragma warning restore CA1031
        {
            LogBuildFailed(logger, context.Request.Method, path, SafeExceptionText.Of(exception));
            parameters = ParamMap.Empty;
        }
        try
        {
            await next(context).ConfigureAwait(false);
        }
        catch (Exception exception)
        {
            // Java 在 catch 里同样写访问日志（结果码 500），再抛出原异常；正常路径的异常已由异常中间件转成响应，到这里的是响应已开始后
            // 或客户端断开时的异常。结果信息 Java 取根因消息原文，这里取安全摘要
            TrySubmitAccess(context, dispatcher, clock, state, begin, parameters, path, exception);
            throw;
        }
        TrySubmitAccess(context, dispatcher, clock, state, begin, parameters, path, null);
    }

    private void TrySubmitAccess(HttpContext context, ApiLogDispatcher dispatcher, AppClock clock, ApiLogState state, DateTime begin,
        ParamMap parameters, string path, Exception? exception)
    {
        try
        {
            SubmitAccess(context, dispatcher, clock, state, begin, parameters, exception);
        }
#pragma warning disable CA1031 // 日志组装失败只记应用日志，不影响已写出的响应
        catch (Exception buildException)
#pragma warning restore CA1031
        {
            LogBuildFailed(logger, context.Request.Method, path, SafeExceptionText.Of(buildException));
        }
    }

    /// <summary>
    /// 读入整个请求体（上限与 JSON 请求体解析相同）并倒回开头，之后的读取看到同样的字节；超出上限或读取失败时不缓存。
    /// </summary>
    private static async Task<byte[]?> CacheBodyAsync(HttpRequest request, CancellationToken cancellationToken)
    {
        request.EnableBuffering();
        try
        {
            using var buffer = new MemoryStream();
            var chunk = new byte[16 * 1024];
            int read;
            while ((read = await request.Body.ReadAsync(chunk, cancellationToken).ConfigureAwait(false)) > 0)
            {
                if (buffer.Length + read > JsonInputFormatter.MaxBodyBytes)
                {
                    return null;
                }
                await buffer.WriteAsync(chunk.AsMemory(0, read), cancellationToken).ConfigureAwait(false);
            }
            return buffer.ToArray();
        }
        catch (Exception exception) when (exception is IOException or BadHttpRequestException or OperationCanceledException)
        {
            return null;
        }
        finally
        {
            if (request.Body.CanSeek)
            {
                request.Body.Position = 0;
            }
        }
    }

    private static void SubmitAccess(HttpContext context, ApiLogDispatcher dispatcher, AppClock clock, ApiLogState state, DateTime begin,
        ParamMap parameters, Exception? exception)
    {
        var route = state.Route;
        if (route is { Disabled: true })
        {
            return;
        }
        var user = context.GetLoginUser();
        var end = clock.Now();
        var method = context.Request.Method;
        var (code, msg) = exception is not null
            ? (GlobalErrorCodes.InternalServerError.Code, ApiLogExceptions.Summary(RootCause(exception)))
            : state.Result ?? (0, "");
        int? operateType = route is null ? null : ApiLogRoutes.OperateTypeOf(route, method);
        // 访问其它租户时，TenantVisitContextInterceptor#afterCompletion 已换回用户自己的租户
        var tenantId = user is { IsVisiting: true } ? user.TenantId : RequestSecurityState.Of(context).TenantId ?? 0;
        dispatcher.SubmitAccess(new ApiAccessLogRecord
        {
            UserId = user?.Id ?? 0,
            UserType = user?.UserType ?? ApiLogRequests.UserTypeByPath(context),
            RequestMethod = method,
            RequestUrl = ApiLogRequests.RequestUri(context),
            RequestParams = route is { RequestDisabled: true }
                ? null
                : ApiLogParams.AccessRequestParams(parameters, state.Body, state.SanitizeKeys(context)),
            UserIp = context.GetClientIp(),
            UserAgent = context.GetUserAgent(),
            OperateModule = route is { Module.Length: > 0 } ? route.Module : null,
            OperateName = route is { Name.Length: > 0 } ? route.Name : null,
            OperateType = operateType,
            BeginTime = begin,
            EndTime = end,
            Duration = (int)(end - begin).TotalMilliseconds,
            ResultCode = code,
            ResultMsg = msg,
            TenantId = tenantId,
        });
    }

    private static Exception RootCause(Exception exception)
    {
        while (exception.InnerException is { } inner)
        {
            exception = inner;
        }
        return exception;
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "采集或组装 API 访问日志失败 method={Method} path={Path} error={Error}")]
    private static partial void LogBuildFailed(ILogger logger, string method, string path, string error);
}

/// <summary>
/// 两种日志共用的请求信息。
/// </summary>
internal static class ApiLogRequests
{
    /// <summary>
    /// hutool getParamMap：Servlet 参数表（查询串在前，再接表单体或 multipart 字段，范围与接口绑定相同，见
    /// <see cref="ServletParameters.IsFormBody"/>）。multipart 用 <see cref="ServletMultipart"/> 的解析结果，urlencoded 表单仍用
    /// ReadFormAsync；表单解析失败时只取查询串。
    /// </summary>
    public static async Task<ParamMap> ParamMapAsync(HttpContext context)
    {
        var request = context.Request;
        var names = new List<string>();
        var values = new Dictionary<string, List<string>>(StringComparer.Ordinal);
        void Add(string name, IEnumerable<string?> items)
        {
            if (!values.TryGetValue(name, out var list))
            {
                names.Add(name);
                values[name] = list = [];
            }
            list.AddRange(items.Select(item => item ?? ""));
        }
        foreach (var (name, items) in request.Query)
        {
            Add(name, items);
        }
        if (await ServletMultipart.GetAsync(context).ConfigureAwait(false) is { } multipart)
        {
            // multipart 按 Tomcat 语义解析；解析失败时没有字段，参数表只有查询串
            foreach (var name in multipart.Names)
            {
                Add(name, multipart.GetValues(name));
            }
        }
        else if (ServletParameters.IsFormBody(request))
        {
            try
            {
                var form = await request.ReadFormAsync(context.RequestAborted).ConfigureAwait(false);
                foreach (var (name, items) in form)
                {
                    Add(name, items);
                }
            }
            catch (Exception exception) when (exception is InvalidDataException or IOException or BadHttpRequestException)
            {
                // 表单体无法解析：参数表只有查询串
            }
        }
        return names.Count == 0 ? ParamMap.Empty : new ParamMap(names.Select(name => (name, (IReadOnlyList<string>)values[name])));
    }

    /// <summary>HttpServletRequest#getRequestURI：请求行里的路径，不含查询串、不解码。</summary>
    public static string RequestUri(HttpContext context)
    {
        var raw = context.Features.Get<IHttpRequestFeature>()?.RawTarget ?? "";
        var question = raw.IndexOf('?', StringComparison.Ordinal);
        var path = question >= 0 ? raw[..question] : raw;
        return path.StartsWith('/') ? path : context.Request.PathBase.Add(context.Request.Path).ToUriComponent();
    }

    /// <summary>WebFrameworkUtils#getLoginUserType：匿名时按路径前缀（/admin-api 管理员、/app-api 会员，其它为 0）。</summary>
    public static int UserTypeByPath(HttpContext context) => RouteMatching.ExpectedUserType(context) ?? 0;

    /// <summary>
    /// GlobalExceptionHandler#createExceptionLog：系统异常时写错误日志，租户取当时的租户（切换租户后是访问的租户）。
    /// </summary>
    public static async Task SubmitErrorAsync(HttpContext context, Exception exception)
    {
        if (context.RequestServices.GetService<ApiLogDispatcher>() is not { } dispatcher)
        {
            return;
        }
        var state = ApiLogState.Of(context);
        var clock = context.RequestServices.GetRequiredService<AppClock>();
        var user = context.GetLoginUser();
        var parameters = await ParamMapAsync(context).ConfigureAwait(false);
        var record = new ApiErrorLogRecord
        {
            UserId = user?.Id ?? 0,
            UserType = user?.UserType ?? UserTypeByPath(context),
            RequestMethod = context.Request.Method,
            RequestUrl = RequestUri(context),
            RequestParams = ApiLogParams.ErrorRequestParams(parameters, state?.Body,
                state?.SanitizeKeys(context) ?? ApiLogRoutes.FamilySanitizeKeys(context.Request.Method, null, context.Request.Path.Value ?? "")),
            UserIp = context.GetClientIp(),
            UserAgent = context.GetUserAgent(),
            ExceptionTime = clock.Now(),
            Operator = user?.Id,
            TenantId = RequestSecurityState.Of(context).TenantId ?? 0,
        };
        dispatcher.SubmitError(ApiLogExceptions.Fill(record, exception));
    }
}

/// <summary>
/// GlobalResponseBodyHandler#beforeBodyWrite：Controller 与 MVC 内的错误响应（校验失败、权限不足）写出 CommonResult 时记下结果码。
/// 授权过滤器短路的结果同样经过这里（IAlwaysRunResultFilter）。
/// </summary>
internal sealed class ApiLogResultFilter : IAlwaysRunResultFilter
{
    public void OnResultExecuting(ResultExecutingContext context)
    {
        if (context.Result is ObjectResult { Value: ICommonResult result })
        {
            ApiLogState.RecordResult(context.HttpContext, result.Code, result.Msg);
        }
    }

    public void OnResultExecuted(ResultExecutedContext context)
    {
    }
}
