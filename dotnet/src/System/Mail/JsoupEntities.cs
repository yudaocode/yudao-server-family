using System.Globalization;

namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可见同目录 NOTICE。
// 对应 Entities：命名实体表与 base 转义集，不依赖 .NET 的 WebUtility.HtmlDecode。
internal static partial class JsoupEntities
{
    private static readonly Dictionary<string, string> Table = Build();

    // 对应 Jsoup 的 base 转义集（也是不带分号也能识别的 106 个传统实体）
    private static readonly HashSet<string> BaseNames = new(StringComparer.Ordinal)
    {
        "AElig", "AMP", "Aacute", "Acirc", "Agrave", "Aring", "Atilde", "Auml", "COPY", "Ccedil",
        "ETH", "Eacute", "Ecirc", "Egrave", "Euml", "GT", "Iacute", "Icirc", "Igrave", "Iuml", "LT", "Ntilde", "Oacute",
        "Ocirc", "Ograve", "Oslash", "Otilde", "Ouml", "QUOT", "REG", "THORN", "Uacute", "Ucirc", "Ugrave", "Uuml", "Yacute",
        "aacute", "acirc", "acute", "aelig", "agrave", "amp", "aring", "atilde", "auml", "brvbar", "ccedil", "cedil", "cent",
        "copy", "curren", "deg", "divide", "eacute", "ecirc", "egrave", "eth", "euml", "frac12", "frac14", "frac34", "gt",
        "iacute", "icirc", "iexcl", "igrave", "iquest", "iuml", "laquo", "lt", "macr", "micro", "middot", "nbsp", "not",
        "ntilde", "oacute", "ocirc", "ograve", "ordf", "ordm", "oslash", "otilde", "ouml", "para", "plusmn", "pound", "quot",
        "raquo", "reg", "sect", "shy", "sup1", "sup2", "sup3", "szlig", "thorn", "times", "uacute", "ucirc", "ugrave", "uml",
        "uuml", "yacute", "yen", "yuml",
    };

    private static Dictionary<string, string> Build()
    {
        var map = new Dictionary<string, string>(2200, StringComparer.Ordinal);
        foreach (var line in Data)
        {
            foreach (var item in line.Split(' '))
            {
                var colon = item.IndexOf(':', StringComparison.Ordinal);
                var name = item[..colon];
                var cps = new List<char>(4);
                foreach (var hex in item[(colon + 1)..].Split(','))
                {
                    var cp = int.Parse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                    cps.AddRange(char.ConvertFromUtf32(cp));
                }

                map[name] = new string([.. cps]);
            }
        }

        return map;
    }

    /// <summary>对应 Entities.codepointsForName：名字（不含分号）对应的 1 或 2 个码点。</summary>
    internal static bool TryGet(string name, out string value)
    {
        return Table.TryGetValue(name, out value!);
    }

    internal static bool IsBase(string name) => BaseNames.Contains(name);

    /// <summary>对应 Entities.findPrefix：输入的最长 base 实体名前缀，没有则返回空串。</summary>
    internal static string FindBasePrefix(string input)
    {
        for (var n = Math.Min(input.Length, 6); n > 0; n--)
        {
            var prefix = input[..n];
            if (BaseNames.Contains(prefix))
            {
                return prefix;
            }
        }

        return "";
    }
}
