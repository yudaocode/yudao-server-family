using System.Text;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.Dal;

/// <summary>
/// JacksonTypeHandler 读写 <c>List&lt;String&gt;</c> 列（站内信模板的 params、OAuth2 客户端的 redirect_uris 等），规则与 Go
/// <c>notify.DecodeParams</c> 及 <c>javajson.WriteString</c> 相同。
/// </summary>
internal static class JacksonStringList
{
    /// <summary>写库：JSON 数组，null 成员写 <c>null</c>，字符串按 Jackson 转义。</summary>
    public static string Encode(IReadOnlyList<string?> items)
    {
        var builder = new StringBuilder("[");
        for (var i = 0; i < items.Count; i++)
        {
            if (i > 0)
            {
                builder.Append(',');
            }
            if (items[i] is { } item)
            {
                JavaJsonText.Write(builder, item);
            }
            else
            {
                builder.Append("null");
            }
        }
        return builder.Append(']').ToString();
    }

    /// <summary>null 列表写 NULL（MyBatis-Plus 对 null 字段不调用类型处理器）。</summary>
    public static string? EncodeNullable(IReadOnlyList<string?>? items) => items is null ? null : Encode(items);

    /// <summary>
    /// 读库：NULL 与空白文本（MyBatis-Plus StringUtils.isBlank，即 Character.isWhitespace）为 null。成员按 Jackson
    /// StringDeserializer：字符串原样，数字取输入里的原文、布尔为 true/false，null 保留；根值不是数组或成员是对象、数组时报错
    /// （<paramref name="column"/> 写进异常文案）。只读第一个根值，其后的文本忽略。
    /// </summary>
    public static List<string?>? Decode(string? text, string column)
    {
        if (!StringUtils.HasText(text))
        {
            return null;
        }
        var value = JavaJsonValue.ParseFirst(text!);
        if (value.IsNull)
        {
            return null;
        }
        if (value.Kind != JavaJsonKind.Array)
        {
            throw new InvalidOperationException(column + " 不是字符串数组");
        }
        var result = new List<string?>(value.Items.Count);
        foreach (var item in value.Items)
        {
            result.Add(item.Kind switch
            {
                JavaJsonKind.Null => null,
                JavaJsonKind.String => item.Text,
                JavaJsonKind.Bool => item.Bool!.Value ? "true" : "false",
                JavaJsonKind.Object or JavaJsonKind.Array => throw new InvalidOperationException(column + " 不是字符串数组"),
                _ => item.NumberText,
            });
        }
        return result;
    }
}
