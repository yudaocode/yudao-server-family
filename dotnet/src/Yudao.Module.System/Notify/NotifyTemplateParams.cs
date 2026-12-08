using System.Text;
using System.Text.RegularExpressions;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.Notify;

/// <summary>
/// 站内信模板参数：参数名的解析与读写、模板内容的格式化（规则与用例取自 Go <c>system/notify/params.go</c>，Go 已对照 Java 实跑）。
/// </summary>
internal static partial class NotifyTemplateParams
{
    /// <summary>
    /// NotifyTemplateServiceImpl.PATTERN_PARAMS <c>\{(.*?)}</c>：预编译的 Pattern 不带 DOTALL，<c>.</c> 不匹配 Java 的行终止符
    /// \n、\r、U+0085、U+2028、U+2029（\t 等其它控制字符照常匹配）。
    /// </summary>
    [GeneratedRegex("\\{([^\\n\\r\\u0085\\u2028\\u2029]*?)}", RegexOptions.CultureInvariant)]
    private static partial Regex ParamsPattern();

    /// <summary>NotifyTemplateServiceImpl#parseTemplateContentParams：按出现顺序取出全部参数名（可重复）。</summary>
    public static List<string> Parse(string content) =>
        ParamsPattern().Matches(content).Select(match => match.Groups[1].Value).ToList();

    /// <summary>参数名列表写库（JacksonTypeHandler，<c>List&lt;String&gt;</c> 写成 JSON 数组）。</summary>
    public static string Encode(IReadOnlyList<string> names)
    {
        var builder = new StringBuilder("[");
        for (var i = 0; i < names.Count; i++)
        {
            if (i > 0)
            {
                builder.Append(',');
            }
            JavaJsonText.Write(builder, names[i]);
        }
        return builder.Append(']').ToString();
    }

    /// <summary>
    /// 读取参数名列表（JacksonTypeHandler，<c>List&lt;String&gt;</c>）：NULL 与空白文本（MyBatis-Plus StringUtils.isBlank，即
    /// Character.isWhitespace）为 null。成员按 Jackson StringDeserializer：字符串原样，数字取输入里的原文、布尔为 true/false，
    /// null 保留；对象与数组报错。只读第一个根值，其后的文本忽略。经接口写入的列总是字符串数组，其它写法只来自历史或导入的数据。
    /// </summary>
    public static List<string?>? Decode(string? text)
    {
        if (!JavaText.HasText(text))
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
            throw new InvalidOperationException("站内信模板的 params 不是字符串数组");
        }
        var result = new List<string?>(value.Items.Count);
        foreach (var item in value.Items)
        {
            result.Add(item.Kind switch
            {
                JavaJsonKind.Null => null,
                JavaJsonKind.String => item.Text,
                JavaJsonKind.Bool => item.Bool!.Value ? "true" : "false",
                JavaJsonKind.Object or JavaJsonKind.Array => throw new InvalidOperationException("站内信模板的 params 不是字符串数组"),
                _ => item.NumberText,
            });
        }
        return result;
    }

    /// <summary>读取站内信的模板参数（JacksonTypeHandler，<c>Map&lt;String, Object&gt;</c>）：NULL 与空白文本为 null。</summary>
    public static JavaJsonValue? DecodeTemplateParams(string? text)
    {
        if (!JavaText.HasText(text))
        {
            return null;
        }
        var value = JavaJsonValue.ParseFirst(text!);
        if (value.IsNull)
        {
            return null;
        }
        if (value.Kind != JavaJsonKind.Object)
        {
            throw new InvalidOperationException("system_notify_message.template_params 不是 JSON 对象");
        }
        return value;
    }

    /// <summary>
    /// NotifyTemplateServiceImpl#formatNotifyTemplateContent（Hutool 5.8.48 StrUtil.format(template, map)）：参数为 null 或空时
    /// 原样返回；否则按 Map 的顺序逐个把 <c>{键}</c> 全部替换成值的 Java toString，值为 null 的键跳过。替换依次进行，前面替换进去的
    /// 文本里的 <c>{键}</c> 也会被后面的键替换。
    /// </summary>
    public static string Format(string content, JavaJsonValue? parameters)
    {
        if (parameters is not { Kind: JavaJsonKind.Object })
        {
            return content;
        }
        for (var i = 0; i < parameters.Keys.Count; i++)
        {
            var value = parameters.Items[i];
            if (value.IsNull)
            {
                continue;
            }
            content = content.Replace("{" + parameters.Keys[i] + "}", value.ToJavaString(), StringComparison.Ordinal);
        }
        return content;
    }
}
