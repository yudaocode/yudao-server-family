using System.Text.RegularExpressions;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Enums;
using Yudao.Module.System.Notify;

namespace Yudao.Module.System.Mail;

/// <summary>邮件模板参数、标题与收件人的处理（规则与用例取自 Go <c>system/mail</c>，Go 已对照 Java 实跑）。</summary>
internal static partial class MailTemplateParams
{
    /// <summary>
    /// Hutool 5.8.48 RegexPool.EMAIL（PatternPool.EMAIL 带 CASE_INSENSITIVE、没有 UNICODE_CASE，只按 ASCII 忽略大小写）：不用
    /// IgnoreCase（.NET 按 Unicode 折叠），把 a-z 写成 a-zA-Z；整串匹配用 <c>\z</c>（.NET 的 <c>$</c> 还匹配末尾换行之前）。表达式没有
    /// 回溯引用与环视，用 NonBacktracking 保证线性时间（同 Go 的 RE2）。
    /// </summary>
    [GeneratedRegex("^(?:(?:[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+(?:\\.[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+)*|\"(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21\\x23-\\x5b\\x5d-\\x7f]|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])*\")@(?:(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?|\\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?|[a-zA-Z0-9-]*[a-zA-Z0-9]:(?:[\\x01-\\x08\\x0b\\x0c\\x0e-\\x1f\\x21-\\x5a\\x53-\\x7f]|\\\\[\\x01-\\x09\\x0b\\x0c\\x0e-\\x7f])+)\\]))\\z",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking)]
    private static partial Regex EmailPattern();

    /// <summary>Hutool Validator.isEmail：null 不合法，否则整串匹配 RegexPool.EMAIL。</summary>
    public static bool IsEmail(string? value) => value is not null && EmailPattern().IsMatch(value);

    public static List<string?>? Decode(string? text) => JacksonStringList.Decode(text, "邮件模板的 params");

    /// <summary>
    /// MailTemplateServiceImpl#parseTemplateTitleAndContentParams：标题的参数名（可重复）在前，再接内容里标题没有的参数名（内容内部同样
    /// 去重）。
    /// </summary>
    public static List<string> ParseTitleAndContent(string title, string content)
    {
        var names = NotifyTemplateParams.Parse(title);
        foreach (var name in NotifyTemplateParams.Parse(content))
        {
            if (!names.Contains(name))
            {
                names.Add(name);
            }
        }
        return names;
    }

    /// <summary>
    /// MailSendServiceImpl#validateTemplateParams：模板的每个参数名都要有非 null 的值；templateParams 为 null 而模板有参数时 Java 空指针，按
    /// 系统异常。
    /// </summary>
    public static void Validate(MailTemplateDO template, JavaJsonValue? templateParams)
    {
        var keys = Decode(template.Params) ?? throw new InvalidOperationException($"邮件模板 {template.Id} 的 params 为 null");
        foreach (var key in keys)
        {
            if (templateParams is null || templateParams.IsNull)
            {
                throw new InvalidOperationException($"邮件模板 {template.Code} 有参数，templateParams 为 null");
            }
            if (key is null)
            {
                throw ServiceException.Of(ErrorCodeConstants.MailSendTemplateParamMiss, "null");
            }
            if (templateParams.Get(key).IsNull)
            {
                throw ServiceException.Of(ErrorCodeConstants.MailSendTemplateParamMiss, key);
            }
        }
    }

    /// <summary>
    /// MailSendServiceImpl#formatMailTitle：替换参数后按 Java 的 replace 链依次反转义实体（不解析 HTML）：<c>&amp;amp;lt;</c> 先变成
    /// <c>&amp;lt;</c> 再变成 <c>&lt;</c>。
    /// </summary>
    public static string FormatTitle(string title, JavaJsonValue? parameters)
    {
        var formatted = NotifyTemplateParams.Format(title, parameters);
        if (formatted.Length == 0)
        {
            return formatted;
        }
        return formatted.Replace("&amp;", "&", StringComparison.Ordinal)
            .Replace("&lt;", "<", StringComparison.Ordinal)
            .Replace("&gt;", ">", StringComparison.Ordinal)
            .Replace("&quot;", "\"", StringComparison.Ordinal)
            .Replace("&#39;", "'", StringComparison.Ordinal)
            .Replace("&nbsp;", " ", StringComparison.Ordinal);
    }

    /// <summary>MailTemplateServiceImpl#formatMailTemplateContent：替换参数后经 Jsoup 处理（<c>&lt;pre&gt;</c> 改 <c>&lt;div&gt;</c>）。</summary>
    public static string FormatContent(string content, JavaJsonValue? parameters) => Jsoup.FormatHtml(NotifyTemplateParams.Format(content, parameters));

    /// <summary>
    /// StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、按 Hutool CharUtil.isBlankChar 去掉首尾空白并丢弃空项（StrUtil.splitTrim），
    /// 与租户 websites 列同一个 TypeHandler。
    /// </summary>
    public static List<string>? SplitMails(string? text) => Tenant.TenantWebsites.Parse(text);
}

/// <summary>
/// 一组收件人（MailSendServiceImpl 的 LinkedHashSet&lt;String&gt;）：只收 Validator.isEmail 合法的地址，按 String#equals（逐字符）去重，
/// 保持首次出现的顺序。列表记顺序、哈希集合判重，n 个地址整体 O(n)（修订前用 List.Contains 逐个扫描，为 O(n²)）。
/// </summary>
internal sealed class MailAddressSet
{
    private readonly HashSet<string> _seen = new(StringComparer.Ordinal);

    /// <summary>按首次出现顺序的地址。</summary>
    public List<string> Items { get; } = [];

    public void AddValid(IEnumerable<string?>? mails)
    {
        if (mails is null)
        {
            return;
        }
        foreach (var mail in mails)
        {
            if (MailTemplateParams.IsEmail(mail) && _seen.Add(mail!))
            {
                Items.Add(mail!);
            }
        }
    }
}
