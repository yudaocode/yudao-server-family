using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Metadata;

namespace Yudao.Framework.ApiLog;

/// <summary>
/// 一条路由在访问日志里的元数据，对应 Java 控制器类上的 @Tag(name)、方法上的 @Operation(summary) 与 @ApiAccessLog
/// （ApiAccessLogFilter#buildApiAccessLog）。表由 <c>dotnet/scripts/gen-apilog-routes.py</c> 从固定 Java 生成。
/// </summary>
/// <param name="Module">operate_module：@Tag.name。</param>
/// <param name="Name">operate_name：@Operation.summary。</param>
/// <param name="OperateType">@ApiAccessLog(operateType) 的第一个值；-1 表示按 HTTP 方法推断。</param>
/// <param name="Disabled">@ApiAccessLog(enable = false)：不记访问日志。</param>
/// <param name="RequestDisabled">@ApiAccessLog(requestEnable = false)：访问日志不记 request_params（错误日志照常记）。</param>
/// <param name="SanitizeKeys">@ApiAccessLog(sanitizeKeys)：在默认敏感键之外再删除的键。</param>
internal sealed record ApiLogRoute(
    string Module,
    string Name,
    int OperateType = -1,
    bool Disabled = false,
    bool RequestDisabled = false,
    string[]? SanitizeKeys = null);

/// <summary>
/// 路由元数据的查找与操作分类推断。
/// </summary>
internal static class ApiLogRoutes
{
    /// <summary>
    /// 在 Java 注解之外有意多删的键（与 Go 第 13 节一致）：能看 API 日志的权限与这些接口的权限相互独立，Java 这些接口没有
    /// @ApiAccessLog(sanitizeKeys)，会原样记下。只用于脱敏，与是否匹配到处理器无关。
    /// </summary>
    private static readonly Dictionary<string, string[]> FamilySanitizeKeyMap = new(StringComparer.Ordinal)
    {
        ["POST /admin-api/infra/config/create"] = ["value"],
        ["PUT /admin-api/infra/config/update"] = ["value"],
        ["POST /admin-api/infra/file/create"] = ["url"],
        ["POST /app-api/infra/file/create"] = ["url"],
        ["POST /admin-api/system/auth/login"] = ["socialCode", "socialState"],
        ["POST /admin-api/system/auth/social-login"] = ["code", "state"],
        ["POST /admin-api/system/social-user/bind"] = ["code", "state"],
        ["POST /admin-api/system/social-client/create"] = ["clientSecret"],
        ["PUT /admin-api/system/social-client/update"] = ["clientSecret"],
        ["POST /admin-api/system/oauth2-client/create"] = ["secret"],
        ["PUT /admin-api/system/oauth2-client/update"] = ["secret"],
        ["DELETE /admin-api/system/oauth2-token/delete-list"] = ["accessTokens"],
        ["POST /admin-api/system/auth/sms-login"] = ["code"],
        ["POST /admin-api/system/auth/reset-password"] = ["code"],
    };

    /// <summary>未匹配路由时按路径查找：（路径, 键）按「路径 键」排序，结果顺序固定。</summary>
    private static readonly (string Path, string Key)[] SortedFamilyRules = FamilySanitizeKeyMap
        .SelectMany(pair => pair.Value.Select(key => (Path: pair.Key[(pair.Key.IndexOf(' ', StringComparison.Ordinal) + 1)..], Key: key)))
        .OrderBy(rule => rule.Path + " " + rule.Key, StringComparer.Ordinal)
        .ToArray();

    /// <summary>
    /// 按 HTTP 方法与 Spring 路径模式（含 /admin-api 前缀）查 Java 路由的元数据，并合入有意多删的键。
    /// HEAD 由 GET 映射处理，元数据按 GET 查。
    /// </summary>
    public static ApiLogRoute? Lookup(string method, string pattern)
    {
        var key = RouteKey(method, pattern);
        if (!ApiRoutes.All.TryGetValue(key, out var route))
        {
            return null;
        }
        if (FamilySanitizeKeyMap.TryGetValue(key, out var extra))
        {
            route = route with { SanitizeKeys = [.. route.SanitizeKeys ?? [], .. extra] };
        }
        return route;
    }

    /// <summary>不在 Java 路由表里的端点：操作模块、操作名取标签与摘要，其余取 <see cref="ApiAccessLogAttribute"/>（方法上的优先于类上的）。</summary>
    public static ApiLogRoute FromMetadata(EndpointMetadataCollection metadata)
    {
        var module = metadata.GetMetadata<ITagsMetadata>()?.Tags is { Count: > 0 } tags ? tags[0] : "";
        var name = metadata.GetMetadata<IEndpointSummaryMetadata>()?.Summary ?? "";
        return metadata.GetMetadata<ApiAccessLogAttribute>() is { } log
            ? new ApiLogRoute(module, name, log.OperateType, !log.Enable, !log.RequestEnable, log.SanitizeKeys)
            : new ApiLogRoute(module, name);
    }

    /// <summary>
    /// 还没有匹配到处理器时日志的额外脱敏键：有路由模式时按方法与模式取；没有时按规整后的请求路径与规则逐个比较，不看方法。
    /// </summary>
    public static string[]? FamilySanitizeKeys(string method, string? pattern, string requestPath)
    {
        if (pattern is not null)
        {
            return FamilySanitizeKeyMap.TryGetValue(RouteKey(method, pattern), out var extra) ? [.. extra] : null;
        }
        if (requestPath.Length == 0)
        {
            return null;
        }
        var cleaned = CleanPath(requestPath);
        var keys = new List<string>();
        foreach (var (path, key) in SortedFamilyRules)
        {
            if (path == cleaned && !keys.Contains(key))
            {
                keys.Add(key);
            }
        }
        return keys.Count == 0 ? null : [.. keys];
    }

    /// <summary>ApiAccessLogFilter#parseOperateLogType：GET 查询、POST 新增、PUT 修改、DELETE 删除，其它方法为 OTHER。</summary>
    public static int OperateTypeOf(ApiLogRoute route, string method)
    {
        if (route.OperateType >= 0)
        {
            return route.OperateType;
        }
        return method switch
        {
            "GET" => OperateType.Get,
            "POST" => OperateType.Create,
            "PUT" => OperateType.Update,
            "DELETE" => OperateType.Delete,
            _ => OperateType.Other,
        };
    }

    private static string RouteKey(string method, string pattern) => (method == "HEAD" ? "GET" : method) + " " + pattern;

    /// <summary>Go path.Clean 的简化：合并重复的 /、去掉 . 段与结尾的 /，处理 .. 段。</summary>
    internal static string CleanPath(string path)
    {
        var parts = new List<string>();
        foreach (var part in path.Split('/'))
        {
            if (part.Length == 0 || part == ".")
            {
                continue;
            }
            if (part == "..")
            {
                if (parts.Count > 0)
                {
                    parts.RemoveAt(parts.Count - 1);
                }
                continue;
            }
            parts.Add(part);
        }
        return "/" + string.Join('/', parts);
    }
}
