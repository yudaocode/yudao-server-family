using System.Text.Json;
using Yudao.Framework.Common.Util;

namespace Yudao.Module.System.Dal;

/// <summary>
/// Java <c>Set&lt;Long&gt;</c> + JacksonTypeHandler 的列（system_role.data_scope_dept_ids、system_tenant_package.menu_ids），
/// 库里存 JSON 数组文本（如 <c>[1,2]</c>）。
/// </summary>
internal static class JsonLongSet
{
    /// <summary>
    /// 读取：NULL 与空白文本得到 null（AbstractJsonTypeHandler 对 StringUtils.isBlank 的文本返回 null），<c>[]</c> 得到空集合；
    /// null 成员丢弃（数据权限计算时 CollUtil.addAll 会加入 null，IN 条件里的 null 匹配不到行；菜单过滤时 null 不等于任何编号）。
    /// </summary>
    public static List<long>? Parse(string? text)
    {
        if (!StringUtils.HasText(text))
        {
            return null;
        }
        using var document = JsonDocument.Parse(text!);
        var result = new List<long>();
        foreach (var element in document.RootElement.EnumerateArray())
        {
            if (element.ValueKind == JsonValueKind.Number)
            {
                result.Add(element.GetInt64());
            }
            else if (element.ValueKind == JsonValueKind.String && long.TryParse(element.GetString(), out var value))
            {
                result.Add(value);
            }
        }
        return result;
    }

    /// <summary>
    /// 响应用的读取：同 <see cref="Parse"/>，但保留历史数据里的 null 成员（Java JacksonTypeHandler 读成含 null 的 HashSet，
    /// 响应里照样输出 null）。授权、数据权限等计算仍用 <see cref="Parse"/> 的非空投影。
    /// </summary>
    public static List<long?>? ParseWithNulls(string? text)
    {
        if (!StringUtils.HasText(text))
        {
            return null;
        }
        using var document = JsonDocument.Parse(text!);
        var result = new List<long?>();
        foreach (var element in document.RootElement.EnumerateArray())
        {
            if (element.ValueKind == JsonValueKind.Null)
            {
                result.Add(null);
            }
            else if (element.ValueKind == JsonValueKind.Number)
            {
                result.Add(element.GetInt64());
            }
            else if (element.ValueKind == JsonValueKind.String && long.TryParse(element.GetString(), out var value))
            {
                result.Add(value);
            }
        }
        return result;
    }

    /// <summary>
    /// 写入含 null 成员的 Set&lt;Long&gt;：Jackson 把 null 成员写成 <c>null</c>，形如 <c>[1,null]</c>（Java TenantPackageDO.java:51、RoleDO.java:75
    /// 的 JacksonTypeHandler 原样存进 JSON 列）。
    /// </summary>
    public static string FormatWithNulls(IEnumerable<long?> ids) =>
        "[" + string.Join(",", ids.Select(id => id is { } value ? value.ToString(global::System.Globalization.CultureInfo.InvariantCulture) : "null")) + "]";

    /// <summary>写入：Jackson 序列化 Set&lt;Long&gt;，形如 <c>[1,2]</c>。</summary>
    public static string Format(IEnumerable<long> ids) => "[" + string.Join(",", ids.Select(id => id.ToString(global::System.Globalization.CultureInfo.InvariantCulture))) + "]";
}
