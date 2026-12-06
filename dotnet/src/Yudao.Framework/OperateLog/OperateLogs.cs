using System.Text;
using Microsoft.Extensions.Logging;
using Yudao.Framework.ApiLog;

namespace Yudao.Framework.OperateLog;

/// <summary>
/// 一条待写入的操作日志中由 Java <c>@LogRecord</c>（mzt-biz-log 3.0.6）决定的部分：模块、操作名、业务编号、操作内容、拓展字段。
/// 业务 service 在事务内只生成记录，最外层 service 确认提交成功后再交给 <see cref="IOperateLogWriter"/>；回滚时不写。
/// </summary>
public sealed record OperateLogRecord(string Type, string SubType, long BizId, string Action, string Extra = "");

/// <summary>
/// 操作人与请求信息（yudao LogRecordServiceImpl#fillUserFields、fillRequestFields）。匿名请求的 UserId 为 null。
/// </summary>
public sealed record OperateLogRequest(long? UserId, int UserType, string Method, string Url, string UserIp, string UserAgent);

/// <summary>
/// 写入操作日志，由 System 的操作日志服务实现。
/// </summary>
public interface IOperateLogWriter
{
    Task CreateOperateLogsAsync(long tenantId, OperateLogRequest request, IReadOnlyList<OperateLogRecord> records);
}

/// <summary>
/// 提交成功后写入操作日志。与 Java 的差异：Java 由 mzt-biz-log 在方法返回后异步写入，这里同步写入；写入失败只记日志，
/// 不影响已提交的业务结果。匿名请求不写：Java fillUserFields 留空 userId，异步写入违反 user_id 的 NOT NULL 而失败，不留记录。
/// </summary>
public sealed partial class OperateLogDispatcher(IOperateLogWriter writer, ILogger<OperateLogDispatcher> logger)
{
    public async Task DispatchAsync(long tenantId, OperateLogRequest request, params OperateLogRecord[] records)
    {
        if (records.Length == 0 || request.UserId is null)
        {
            return;
        }
        try
        {
            await writer.CreateOperateLogsAsync(tenantId, request, records).ConfigureAwait(false);
        }
#pragma warning disable CA1031 // 操作日志写入失败只记日志，与 Java 异步写入失败不影响业务一致
        catch (Exception exception)
#pragma warning restore CA1031
        {
            // 只记安全文本：驱动消息可能回显写入的值（如 Duplicate entry），与 API 日志的防御一致
            LogWriteFailed(logger, request.Url, records.Length, SafeExceptionText.Of(exception));
        }
    }

    [LoggerMessage(Level = LogLevel.Error, Message = "写入操作日志失败 url={Url} count={Count} error={Error}")]
    private static partial void LogWriteFailed(ILogger logger, string url, int count, string error);
}

/// <summary>
/// 字段差异（<c>{_DIFF{#updateReqVO}}</c> + <c>@DiffLogField</c>），文案取 mzt-biz-log 默认模板：
/// <list type="bullet">
/// <item>修改：<c>【字段】从【旧】修改为【新】</c>；旧值为 null：<c>【字段】从【空】修改为【新】</c>；新值为 null：<c>删除了【字段】：【旧】</c>；</item>
/// <item>集合：<c>【字段】添加了【a，b】</c>、<c>【字段】删除了【x】</c>、<c>【字段】添加了【a】删除了【x】</c>；</item>
/// <item>字段之间用 <c>；</c> 分隔，按 Java 属性名的字母序（java-object-diff 按 Introspector 遍历）。</item>
/// </list>
/// </summary>
public sealed class OperateLogDiff
{
    private readonly List<Entry> _entries = [];

    /// <summary>普通字段：按原样比较与显示，null 表示 Java 的 null。</summary>
    public OperateLogDiff Scalar(string property, string name, string? oldValue, string? newValue) =>
        ScalarShown(property, name, oldValue, newValue, oldValue ?? "", newValue ?? "");

    /// <summary>带解析函数的字段（如部门编号显示为部门名）：比较原始值，显示解析后的值。</summary>
    public OperateLogDiff ScalarShown(string property, string name, string? oldValue, string? newValue, string oldShown, string newShown)
    {
        _entries.Add(new Entry(property, name, true, oldValue, newValue, oldShown, newShown, [], []));
        return this;
    }

    /// <summary>集合字段：added、removed 是已解析的显示值。</summary>
    public OperateLogDiff Set(string property, string name, IReadOnlyList<string> added, IReadOnlyList<string> removed)
    {
        _entries.Add(new Entry(property, name, false, null, null, "", "", added, removed));
        return this;
    }

    /// <summary>差异文案，没有变化时为空串。</summary>
    public override string ToString()
    {
        var parts = new List<string>();
        foreach (var entry in _entries.OrderBy(entry => entry.Property, StringComparer.Ordinal))
        {
            if (entry.IsScalar)
            {
                if (entry.Old == entry.New)
                {
                    continue;
                }
                if (entry.Old is null)
                {
                    parts.Add($"【{entry.Name}】从【空】修改为【{entry.NewShown}】");
                }
                else if (entry.New is null)
                {
                    parts.Add($"删除了【{entry.Name}】：【{entry.OldShown}】");
                }
                else
                {
                    parts.Add($"【{entry.Name}】从【{entry.OldShown}】修改为【{entry.NewShown}】");
                }
                continue;
            }
            // LogRecordProperties#formatList 按拼好的文本判断是否为空
            var added = ListContent(entry.Added);
            var removed = ListContent(entry.Removed);
            if (added.Length > 0 && removed.Length > 0)
            {
                parts.Add($"【{entry.Name}】添加了【{added}】删除了【{removed}】");
            }
            else if (added.Length > 0)
            {
                parts.Add($"【{entry.Name}】添加了【{added}】");
            }
            else if (removed.Length > 0)
            {
                parts.Add($"【{entry.Name}】删除了【{removed}】");
            }
        }
        return string.Join("；", parts);
    }

    /// <summary>DefaultDiffItemsToLogContentService#listToContent：元素后各接一个「，」，再去掉末尾的一个。</summary>
    private static string ListContent(IReadOnlyList<string> items)
    {
        var builder = new StringBuilder();
        foreach (var item in items)
        {
            builder.Append(item).Append('，');
        }
        if (builder.Length > 0)
        {
            builder.Length--;
        }
        return builder.ToString();
    }

    private sealed record Entry(
        string Property,
        string Name,
        bool IsScalar,
        string? Old,
        string? New,
        string OldShown,
        string NewShown,
        IReadOnlyList<string> Added,
        IReadOnlyList<string> Removed);
}
