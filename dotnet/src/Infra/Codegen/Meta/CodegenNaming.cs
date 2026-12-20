using System.Text;

namespace Yudao.Module.Infra.Codegen.Meta;

/// <summary>
/// 代码生成用到的 hutool 5.8.48 字符串工具（CharSequenceUtil、NamingCase）与 MyBatis Plus NamingStrategy，规则同 Go
/// <c>internal/infra/codegen/naming.go</c>。大小写转换按 Unicode 码点逐个映射（Java Character#toUpperCase 的单字符映射）。
/// </summary>
internal static class CodegenNaming
{
    /// <summary>hutool upperFirst：首字符转大写。</summary>
    public static string UpperFirst(string text) => MapFirst(text, Rune.ToUpperInvariant);

    /// <summary>hutool lowerFirst：首字符转小写。</summary>
    public static string LowerFirst(string text) => MapFirst(text, Rune.ToLowerInvariant);

    private static string MapFirst(string text, Func<Rune, Rune> map)
    {
        if (text.Length == 0)
        {
            return text;
        }
        Rune.DecodeFromUtf16(text, out var first, out var consumed);
        return map(first).ToString() + text[consumed..];
    }

    /// <summary>hutool removePrefix：区分大小写地去掉前缀。</summary>
    public static string RemovePrefix(string text, string prefix) =>
        prefix.Length > 0 && text.StartsWith(prefix, StringComparison.Ordinal) ? text[prefix.Length..] : text;

    /// <summary>hutool equalsIgnoreCase。</summary>
    public static bool EqualsIgnoreCase(string a, string b) => string.Equals(ToLower(a), ToLower(b), StringComparison.Ordinal);

    /// <summary>hutool endWithIgnoreCase。</summary>
    public static bool EndsWithIgnoreCase(string text, string suffix) => ToLower(text).EndsWith(ToLower(suffix), StringComparison.Ordinal);

    /// <summary>hutool removeSuffixIgnoreCase。</summary>
    public static string RemoveSuffixIgnoreCase(string text, string suffix) =>
        suffix.Length > 0 && EndsWithIgnoreCase(text, suffix) ? text[..^suffix.Length] : text;

    /// <summary>hutool subBefore(text, sep, false)：第一个分隔符之前；没有分隔符时为原串。</summary>
    public static string SubBefore(string text, string separator)
    {
        var index = text.IndexOf(separator, StringComparison.Ordinal);
        return index < 0 ? text : text[..index];
    }

    /// <summary>hutool subAfter(text, sep, false)：第一个分隔符之后；没有分隔符时为空串。</summary>
    public static string SubAfter(string text, string separator)
    {
        var index = text.IndexOf(separator, StringComparison.Ordinal);
        return index < 0 ? "" : text[(index + separator.Length)..];
    }

    /// <summary>按码点转小写（Java String#toLowerCase 的单字符映射部分）。</summary>
    public static string ToLower(string text) => MapRunes(text, Rune.ToLowerInvariant);

    /// <summary>按码点转大写。</summary>
    public static string ToUpper(string text) => MapRunes(text, Rune.ToUpperInvariant);

    private static string MapRunes(string text, Func<Rune, Rune> map)
    {
        var builder = new StringBuilder(text.Length);
        foreach (var rune in text.EnumerateRunes())
        {
            builder.Append(map(rune).ToString());
        }
        return builder.ToString();
    }

    /// <summary>hutool toCamelCase(text, '_')：不含 <c>_</c> 时原样返回；否则 <c>_</c> 之后的字符大写，其余小写，丢弃 <c>_</c>。</summary>
    public static string ToCamelCase(string text)
    {
        if (!text.Contains('_', StringComparison.Ordinal))
        {
            return text;
        }
        var builder = new StringBuilder(text.Length);
        var upper = false;
        foreach (var rune in text.EnumerateRunes())
        {
            if (rune.Value == '_')
            {
                upper = true;
            }
            else if (upper)
            {
                builder.Append(Rune.ToUpperInvariant(rune).ToString());
                upper = false;
            }
            else
            {
                builder.Append(Rune.ToLowerInvariant(rune).ToString());
            }
        }
        return builder.ToString();
    }

    /// <summary>hutool NamingCase#toSymbolCase：驼峰转分隔符形式，连续大写按专有名词保留（<c>ABCDef</c> → <c>ABC_def</c>）。</summary>
    public static string ToSymbolCase(string text, char symbol)
    {
        var chars = text.EnumerateRunes().ToArray();
        var builder = new StringBuilder(text.Length + 4);
        for (var i = 0; i < chars.Length; i++)
        {
            var c = chars[i];
            if (Rune.IsUpper(c))
            {
                var hasNext = i + 1 < chars.Length;
                var next = hasNext ? chars[i + 1] : default;
                var nextLowerOrNone = !hasNext || Rune.IsLower(next);
                if (i == 0 || chars[i - 1].Value == symbol)
                {
                    if (nextLowerOrNone)
                    {
                        c = Rune.ToLowerInvariant(c);
                    }
                }
                else if (Rune.IsLower(chars[i - 1]))
                {
                    builder.Append(symbol);
                    if (nextLowerOrNone || (hasNext && next.Value is >= '0' and <= '9'))
                    {
                        c = Rune.ToLowerInvariant(c);
                    }
                }
                else if (hasNext && Rune.IsLower(next))
                {
                    builder.Append(symbol);
                    c = Rune.ToLowerInvariant(c);
                }
            }
            builder.Append(c.ToString());
        }
        return builder.ToString();
    }

    /// <summary>CodegenBuilder#sanitizeComment：英文双引号、单引号换成中文引号。</summary>
    public static string SanitizeComment(string comment) =>
        comment.Replace("\"", "“", StringComparison.Ordinal).Replace("'", "‘", StringComparison.Ordinal);

    /// <summary>hutool StrUtil.count：不重叠的出现次数。</summary>
    public static int CountOf(string text, string needle)
    {
        if (needle.Length == 0)
        {
            return 0;
        }
        var count = 0;
        for (var index = text.IndexOf(needle, StringComparison.Ordinal); index >= 0;
             index = text.IndexOf(needle, index + needle.Length, StringComparison.Ordinal))
        {
            count++;
        }
        return count;
    }

    /// <summary>yudao StrUtils.removeLineContains：按 <c>\n</c> 切分（Java split 丢弃末尾空串），去掉包含指定内容的行。</summary>
    public static string RemoveLineContains(string content, string sequence)
    {
        if (content.Length == 0 || sequence.Length == 0)
        {
            return content;
        }
        var lines = content.Split('\n').ToList();
        while (lines.Count > 0 && lines[^1].Length == 0)
        {
            lines.RemoveAt(lines.Count - 1);
        }
        return string.Join('\n', lines.Where(line => !line.Contains(sequence, StringComparison.Ordinal)));
    }

    /// <summary>
    /// MyBatis Plus NamingStrategy#underlineToCamel：全大写（含数字、<c>_</c>、<c>/</c>）或同时含大写与 <c>_</c>/<c>/</c> 时先整体
    /// 转小写，再按 <c>_</c> 切分、去掉空段，第一段首字母小写、其余段首字母大写。
    /// </summary>
    public static string UnderlineToCamel(string name)
    {
        if (name.Trim().Length == 0)
        {
            return "";
        }
        bool capitalMode = true, hasUpper = false, hasSeparator = false;
        foreach (var c in name)
        {
            var upper = c is >= 'A' and <= 'Z';
            var separator = c is '_' or '/';
            hasUpper |= upper;
            hasSeparator |= separator;
            if (!(upper || separator || c is >= '0' and <= '9'))
            {
                capitalMode = false;
            }
        }
        if (capitalMode || (hasUpper && hasSeparator))
        {
            name = ToLower(name);
        }
        var builder = new StringBuilder(name.Length);
        foreach (var part in name.Split('_'))
        {
            if (part.Trim().Length == 0)
            {
                continue;
            }
            builder.Append(builder.Length == 0 ? LowerFirst(part) : UpperFirst(part));
        }
        return builder.ToString();
    }

    /// <summary>Java String#compareTo：按 UTF-16 码元比较（即 .NET 的序数比较）。</summary>
    public static int JavaCompare(string a, string b) => string.CompareOrdinal(a, b);
}
