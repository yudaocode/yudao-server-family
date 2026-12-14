using System.Text;

namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley <https://jsoup.org/>），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可全文见同目录 NOTICE。
// 对应 MailTemplateServiceImpl#formatMailTemplateContent 在参数替换之后的 Jsoup 处理：
// 整篇文档按 Jsoup.parse、片段按 Jsoup.parseBodyFragment 解析，prettyPrint(false) 输出，<pre> 改写为 <div>。
// 不依赖任何 HTML 解析库，逐段移植 Jsoup 的 Tokeniser、HtmlTreeBuilder、HtmlTreeBuilderState 与 Printer；
// 实体表在 JsoupEntities（不用 WebUtility.HtmlDecode）。
//
// 已知差异：Java 侧字符串来自 JSON 解码，不会有非法 UTF-16；这里同样按 UTF-16 码元处理，孤立代理项原样保留，输出时写成 &#x..;。
internal static class Jsoup
{
    /// <summary>
    /// 空串原样返回；命中 PATTERN_HTML_DOCUMENT 时整篇解析并输出整篇，否则按 body 片段解析并只输出 body 的内部 HTML。
    /// 所有 &lt;pre&gt; 改为不带属性的 &lt;div&gt;，&lt;pre&gt; 内恰好只有一个 &lt;code&gt; 子元素时同时清除 &lt;code&gt; 的属性。
    /// </summary>
    public static string FormatHtml(string html)
    {
        if (html.Length == 0)
        {
            return html;
        }

        var (root, seen) = IsHtmlDocument(html) ? JsoupTreeBuilder.ParseDocument(html) : JsoupTreeBuilder.ParseBodyFragment(html);
        RewritePre(root);
        var sb = new StringBuilder(html.Length + 64);
        new JsoupPrinter(sb, seen).PrintChildren(root);
        return sb.ToString();
    }

    /// <summary>
    /// 对应 Java PATTERN_HTML_DOCUMENT <c>&lt;(?:!doctype|html|head|body)[\s/&gt;]</c>：CASE_INSENSITIVE 只折叠 ASCII，\s 为 [ \t\n\x0B\f\r]。
    /// </summary>
    private static bool IsHtmlDocument(string s)
    {
        var i = 0;
        while ((i = s.IndexOf('<', i)) >= 0)
        {
            i++;
            if (MatchesName(s, i, "!doctype") || MatchesName(s, i, "html") || MatchesName(s, i, "head") || MatchesName(s, i, "body"))
            {
                return true;
            }
        }

        return false;
    }

    private static bool MatchesName(string s, int at, string name)
    {
        if (at + name.Length >= s.Length)
        {
            return false;
        }

        for (var k = 0; k < name.Length; k++)
        {
            var c = s[at + k];
            if (c is >= 'A' and <= 'Z')
            {
                c = (char)(c + ('a' - 'A'));
            }

            if (c != name[k])
            {
                return false;
            }
        }

        return s[at + name.Length] is ' ' or '\t' or '\n' or '\v' or '\f' or '\r' or '/' or '>';
    }

    /// <summary>按文档顺序处理 document.select("pre")：先收集再改写，与 Jsoup 的 Elements 快照一致。</summary>
    private static void RewritePre(JsoupNode root)
    {
        var pres = new List<JsoupNode>();
        var work = new Stack<JsoupNode>();
        work.Push(root);
        while (work.Count > 0)
        {
            var n = work.Pop();
            for (var i = n.Children.Count - 1; i >= 0; i--)
            {
                if (n.Children[i].Kind == JsoupKind.Element)
                {
                    work.Push(n.Children[i]);
                }
            }

            if (n.Kind == JsoupKind.Element && !ReferenceEquals(n, root) && string.Equals(n.Norm, "pre", StringComparison.Ordinal))
            {
                pres.Add(n);
            }
        }

        foreach (var pre in pres)
        {
            if (pre.Children.Count == 1 && pre.Children[0].Kind == JsoupKind.Element && string.Equals(pre.Children[0].Norm, "code", StringComparison.Ordinal))
            {
                pre.Children[0].Attrs = [];
            }

            pre.Name = "div";
            pre.Norm = "div";
            pre.Attrs = [];
        }
    }
}
