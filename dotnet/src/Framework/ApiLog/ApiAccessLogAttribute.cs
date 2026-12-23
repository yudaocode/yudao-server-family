namespace Yudao.Framework.ApiLog;

/// <summary>
/// 访问日志的声明，对应 Java <c>@ApiAccessLog</c>。只用于不在 Java 路由表里的控制器（代码生成的、使用者新增的）；操作模块、操作名取
/// <c>[Tags]</c>、<c>[EndpointSummary]</c>。
/// </summary>
[AttributeUsage(AttributeTargets.Class | AttributeTargets.Method)]
public sealed class ApiAccessLogAttribute : Attribute
{
    /// <summary>是否记录访问日志。</summary>
    public bool Enable { get; set; } = true;

    /// <summary>是否记录请求参数。</summary>
    public bool RequestEnable { get; set; } = true;

    /// <summary>在默认敏感键之外再删除的键。</summary>
    public string[] SanitizeKeys { get; set; } = [];

    /// <summary>操作分类（<see cref="ApiLog.OperateType"/>）；-1 表示按 HTTP 方法推断。</summary>
    public int OperateType { get; set; } = -1;
}
