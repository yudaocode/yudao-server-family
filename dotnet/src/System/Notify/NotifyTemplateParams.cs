using System.Text.RegularExpressions;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;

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
    public static string Encode(IReadOnlyList<string> names) => JacksonStringList.Encode(names);

    /// <summary>
    /// 读取参数名列表（JacksonTypeHandler，<c>List&lt;String&gt;</c>，规则见 <see cref="JacksonStringList.Decode"/>）。经接口写入的列
    /// 总是字符串数组，其它写法只来自历史或导入的数据。
    /// </summary>
    public static List<string?>? Decode(string? text) => JacksonStringList.Decode(text, "站内信模板的 params");

    /// <summary>
    /// 读取日志、消息里的模板参数（JacksonTypeHandler，<c>Map&lt;String, Object&gt;</c>）：NULL 与空白文本为 null；不是 JSON 对象时的内部
    /// 诊断带上来源列（column，默认站内信表）。
    /// </summary>
    public static JavaJsonValue? DecodeTemplateParams(string? text, string column = "system_notify_message.template_params")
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
        if (value.Kind != JavaJsonKind.Object)
        {
            throw new InvalidOperationException(column + " 不是 JSON 对象");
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
