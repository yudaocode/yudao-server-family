using System.Globalization;
using System.Text;

namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可见同目录 NOTICE。
// DOM、标签表与输出（Printer，prettyPrint=false，HTML 语法，base 转义，UTF-8）。

internal enum JsoupKind : byte
{
    Document,
    Element,
    Text,
    Data, // script、style 等的原始文本，输出不转义
    CData, // <![CDATA[...]]>（仅外来内容里出现）
    Comment,
    ProcessingInstruction, // <?target data?>
    Doctype,
}

internal static class JsoupNs
{
    internal const string Html = "html";
    internal const string Svg = "svg";
    internal const string Math = "math";
}

/// <summary>属性；HasVal 为 false 对应 Jsoup 的 null 值（<c>&lt;p foo&gt;</c> 的 foo），输出时折叠成不带等号的形式。</summary>
internal readonly record struct JsoupAttr(string Key, string Val, bool HasVal);

internal sealed class JsoupNode
{
    private static readonly List<JsoupNode> NoChildren = [];
    private static readonly List<JsoupAttr> NoAttrs = [];

    internal JsoupNode(JsoupKind kind)
    {
        Kind = kind;
        if (kind is JsoupKind.Element or JsoupKind.Document)
        {
            Children = [];
            Attrs = [];
        }
        else
        {
            Children = NoChildren;
            Attrs = NoAttrs;
        }
    }

    internal JsoupKind Kind { get; }

    internal JsoupNode? Parent { get; set; }

    internal List<JsoupNode> Children { get; }

    // 元素：Name 为输出的标签名，Norm 为小写名，Ns 为命名空间
    internal string Name { get; set; } = "";

    internal string Norm { get; set; } = "";

    internal string Ns { get; set; } = "";

    internal List<JsoupAttr> Attrs { get; set; }

    // 文本、注释、数据、处理指令的内容；处理指令的 target
    internal string Data { get; set; } = "";

    internal string Target { get; set; } = "";

    // doctype：PubSys 为 "PUBLIC"/"SYSTEM"（未出现时为空）
    internal string DtName { get; set; } = "";

    internal string PubSys { get; set; } = "";

    internal string PublicId { get; set; } = "";

    internal string SystemId { get; set; } = "";

    internal int IndexOf(JsoupNode c)
    {
        for (var i = Children.Count - 1; i >= 0; i--)
        {
            if (ReferenceEquals(Children[i], c))
            {
                return i;
            }
        }

        return -1;
    }

    /// <summary>对应 Node.remove()。</summary>
    internal void Detach()
    {
        if (Parent is null)
        {
            return;
        }

        var p = Parent;
        var i = p.IndexOf(this);
        if (i >= 0)
        {
            p.Children.RemoveAt(i);
        }

        Parent = null;
    }

    /// <summary>对应 Element.appendChild：先从原父节点摘下。</summary>
    internal void AppendChild(JsoupNode c)
    {
        c.Detach();
        c.Parent = this;
        Children.Add(c);
    }

    /// <summary>对应 Node.before(node)：node 插到本节点之前（node 已先摘下）。</summary>
    internal void Before(JsoupNode c)
    {
        var p = Parent!;
        c.Detach();
        var i = p.IndexOf(this);
        c.Parent = p;
        p.Children.Insert(i, c);
    }

    internal bool HasAttr(string key)
    {
        foreach (var a in Attrs)
        {
            if (string.Equals(a.Key, key, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>对应 Element.attr(key)：按 ASCII 忽略大小写取值，缺失或 null 时为空串。</summary>
    internal string AttrOf(string key)
    {
        foreach (var a in Attrs)
        {
            if (JsoupText.EqualFold(a.Key, key))
            {
                return a.Val;
            }
        }

        return "";
    }

    internal int Opts() => JsoupTags.Options(Norm, Ns);

    internal bool IsHtml() => string.Equals(Ns, JsoupNs.Html, StringComparison.Ordinal);

    internal bool IsHtmlNamed(string name) => IsHtml() && string.Equals(Norm, name, StringComparison.Ordinal);

    /// <summary>对应 tag.is(Tag.Data)：HTML 的 iframe、noembed、noframes、script、style、xmp 与 SVG 的 script。</summary>
    internal bool IsDataTag()
    {
        return Ns switch
        {
            JsoupNs.Html => JsoupTags.DataTags.Contains(Norm),
            JsoupNs.Svg => string.Equals(Norm, "script", StringComparison.Ordinal),
            _ => false,
        };
    }
}

/// <summary>字符串小工具：对应 Normalizer、StringUtil 里只认 ASCII 的规则。</summary>
internal static class JsoupText
{
    internal static bool EqualFold(string a, string b)
    {
        if (a.Length != b.Length)
        {
            return false;
        }

        for (var i = 0; i < a.Length; i++)
        {
            var x = a[i];
            var y = b[i];
            if (x is >= 'A' and <= 'Z')
            {
                x = (char)(x + ('a' - 'A'));
            }

            if (y is >= 'A' and <= 'Z')
            {
                y = (char)(y + ('a' - 'A'));
            }

            if (x != y)
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>对应 Normalizer.asciiLowerCase。</summary>
    internal static string Lower(string s)
    {
        for (var i = 0; i < s.Length; i++)
        {
            if (s[i] is >= 'A' and <= 'Z')
            {
                return string.Create(s.Length, s, static (span, src) =>
                {
                    for (var j = 0; j < span.Length; j++)
                    {
                        var c = src[j];
                        span[j] = c is >= 'A' and <= 'Z' ? (char)(c + ('a' - 'A')) : c;
                    }
                });
            }
        }

        return s;
    }

    internal static bool IsWs(int c) => c is ' ' or '\t' or '\n' or '\f' or '\r';

    /// <summary>对应 StringUtil.isBlank：空串或只含 HTML 空白。</summary>
    internal static bool IsBlank(string s)
    {
        foreach (var c in s)
        {
            if (!IsWs(c))
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>码点转字符串；代理项码点（孤立）按单个 UTF-16 码元保存。</summary>
    internal static string CodePointString(int cp)
    {
        if (cp is >= 0xD800 and <= 0xDFFF)
        {
            return ((char)cp).ToString();
        }

        return char.ConvertFromUtf32(cp);
    }

    internal static void AppendCodePoint(StringBuilder sb, int cp)
    {
        if (cp < 0x10000)
        {
            sb.Append((char)cp);
        }
        else
        {
            sb.Append(char.ConvertFromUtf32(cp));
        }
    }
}

/// <summary>对应 HtmlTagOptions 的位与 Tag 的分类表。</summary>
internal static class JsoupTags
{
    internal const int OptScope = 1;
    internal const int OptListScope = 2;
    internal const int OptButtonScope = 4;
    internal const int OptTableScope = 8;
    internal const int OptImpliedEnd = 16;
    internal const int OptThorough = 32;
    internal const int OptSpecial = 64;

    internal static readonly HashSet<string> VoidTags = Set("meta", "link", "base", "frame", "img", "br", "wbr", "embed", "hr", "input", "keygen", "col", "area", "basefont", "bgsound", "param", "source", "track");

    internal static readonly HashSet<string> DataTags = Set("iframe", "noembed", "noframes", "script", "style", "xmp");

    internal static readonly HashSet<string> RcdataTags = Set("title", "textarea");

    private static readonly HashSet<string> ScopeTags = Set("applet", "caption", "html", "marquee", "object", "select", "table", "td", "template", "th");
    private static readonly HashSet<string> MathScope = Set("annotation-xml", "mi", "mn", "mo", "ms", "mtext");
    private static readonly HashSet<string> SvgScope = Set("desc", "foreignobject", "title");
    private static readonly HashSet<string> ListScope = Set("ol", "ul");
    private static readonly HashSet<string> ButtonScope = Set("button");
    private static readonly HashSet<string> TableScope = Set("html", "table", "template");
    private static readonly HashSet<string> ImpliedEnd = Set("dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc");

    private static readonly HashSet<string> Thorough = Set("caption", "colgroup", "dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc", "tbody", "td", "tfoot", "th", "thead", "tr");

    private static readonly HashSet<string> SpecialTags = Set(
        "address", "applet", "area", "article", "aside", "base", "basefont", "bgsound", "blockquote",
        "body", "br", "button", "caption", "center", "col", "colgroup", "dd", "details", "dir", "div", "dl", "dt", "embed",
        "fieldset", "figcaption", "figure", "footer", "form", "frame", "frameset", "h1", "h2", "h3", "h4", "h5", "h6",
        "head", "header", "hgroup", "hr", "html", "iframe", "img", "input", "keygen", "li", "link", "listing", "main",
        "marquee", "menu", "meta", "nav", "noembed", "noframes", "noscript", "object", "ol", "p", "param", "plaintext",
        "pre", "script", "search", "section", "select", "source", "style", "summary", "table", "tbody", "td", "template",
        "textarea", "tfoot", "th", "thead", "title", "tr", "track", "ul", "wbr", "xmp");

    internal static HashSet<string> Set(params string[] names) => new(names, StringComparer.Ordinal);

    internal static int Options(string norm, string ns)
    {
        var opts = 0;
        switch (ns)
        {
            case JsoupNs.Html:
                if (ImpliedEnd.Contains(norm))
                {
                    opts |= OptImpliedEnd;
                }

                if (Thorough.Contains(norm))
                {
                    opts |= OptThorough;
                }

                if (ScopeTags.Contains(norm))
                {
                    opts |= OptScope;
                }

                if (ListScope.Contains(norm))
                {
                    opts |= OptListScope;
                }

                if (ButtonScope.Contains(norm))
                {
                    opts |= OptButtonScope;
                }

                if (TableScope.Contains(norm))
                {
                    opts |= OptTableScope;
                }

                if (SpecialTags.Contains(norm))
                {
                    opts |= OptSpecial;
                }

                break;
            case JsoupNs.Math:
                if (MathScope.Contains(norm))
                {
                    opts |= OptScope | OptSpecial;
                }

                break;
            case JsoupNs.Svg:
                if (SvgScope.Contains(norm))
                {
                    opts |= OptScope | OptSpecial;
                }

                break;
        }

        return opts;
    }
}

/// <summary>输出器：不换行缩进，只按 Jsoup 的转义与自闭合规则写出。</summary>
internal sealed class JsoupPrinter(StringBuilder sb, HashSet<string> seen)
{
    // 对应 Attribute.booleanAttributes
    private static readonly HashSet<string> BooleanAttrs = JsoupTags.Set(
        "allowfullscreen", "async", "autofocus", "checked", "compact", "declare", "default", "defer",
        "disabled", "formnovalidate", "hidden", "inert", "ismap", "itemscope", "multiple", "muted", "nohref", "noresize",
        "noshade", "novalidate", "nowrap", "open", "readonly", "required", "reversed", "seamless", "selected", "sortable",
        "truespeed", "typemustmatch");

    /// <summary>输出 root 的全部子节点（不含 root 自身）；用显式栈遍历，不受嵌套深度影响。</summary>
    internal void PrintChildren(JsoupNode root)
    {
        var stack = new Stack<(JsoupNode Node, int Next)>();
        stack.Push((root, 0));
        while (stack.Count > 0)
        {
            var (node, next) = stack.Pop();
            if (next < node.Children.Count)
            {
                stack.Push((node, next + 1));
                var c = node.Children[next];
                if (c.Kind == JsoupKind.Element)
                {
                    if (OpenElement(c))
                    {
                        stack.Push((c, 0));
                    }
                }
                else
                {
                    Leaf(c);
                }
            }
            else if (!ReferenceEquals(node, root))
            {
                sb.Append("</").Append(node.Name).Append('>');
            }
        }
    }

    private void Leaf(JsoupNode n)
    {
        switch (n.Kind)
        {
            case JsoupKind.Text:
                Escape(sb, n.Data, false);
                break;
            case JsoupKind.Data:
                sb.Append(n.Data);
                break;
            case JsoupKind.CData:
                sb.Append("<![CDATA[").Append(n.Data).Append("]]>");
                break;
            case JsoupKind.Comment:
                sb.Append("<!--").Append(n.Data).Append("-->");
                break;
            case JsoupKind.ProcessingInstruction:
                sb.Append("<?").Append(n.Target).Append(' ').Append(n.Data).Append("?>");
                break;
            case JsoupKind.Doctype:
                Doctype(n);
                break;
        }
    }

    /// <summary>对应 DocumentType#outerHtmlHead：没有 PUBLIC/SYSTEM 标识时写小写 &lt;!doctype。</summary>
    private void Doctype(JsoupNode n)
    {
        sb.Append(JsoupText.IsBlank(n.PublicId) && JsoupText.IsBlank(n.SystemId) ? "<!doctype" : "<!DOCTYPE");
        if (!JsoupText.IsBlank(n.DtName))
        {
            sb.Append(' ').Append(n.DtName);
        }

        if (!JsoupText.IsBlank(n.PubSys))
        {
            sb.Append(' ').Append(n.PubSys);
        }

        if (!JsoupText.IsBlank(n.PublicId))
        {
            sb.Append(" \"").Append(n.PublicId).Append('"');
        }

        if (!JsoupText.IsBlank(n.SystemId))
        {
            var q = n.SystemId.Contains('"', StringComparison.Ordinal) ? '\'' : '"';
            sb.Append(' ').Append(q).Append(n.SystemId).Append(q);
        }

        sb.Append('>');
    }

    /// <summary>写开始标签；没有子节点或是空元素时一并写完并返回 false，否则返回 true 表示要继续写子节点与结束标签。</summary>
    private bool OpenElement(JsoupNode n)
    {
        sb.Append('<').Append(n.Name);
        Attributes(n.Attrs);
        var isVoid = n.IsHtml() && JsoupTags.VoidTags.Contains(n.Norm);
        if (n.Children.Count == 0 || isVoid)
        {
            if (!n.IsHtml() && seen.Contains(n.Ns + ":" + n.Name))
            {
                sb.Append(" />");
            }
            else if (isVoid)
            {
                sb.Append('>');
            }
            else
            {
                sb.Append("></").Append(n.Name).Append('>');
            }

            return false;
        }

        sb.Append('>');

        // pre、listing、textarea 的首个换行会被解析器吞掉，保留下来的开头换行补一个
        if (n.IsHtml() && n.Norm is "pre" or "listing" or "textarea")
        {
            var f = n.Children[0];
            if ((f.Kind is JsoupKind.Text or JsoupKind.CData) && (f.Data.StartsWith('\n') || f.Data.StartsWith('\r')))
            {
                sb.Append('\n');
            }
        }

        return true;
    }

    /// <summary>
    /// 对应 Attributes#html：非法属性名按 [\x00-\x1f\x7f-\x9f "'/=]+ 替换成 _，替换后与已有名字（忽略大小写）重名时前面再补 _。
    /// </summary>
    private void Attributes(List<JsoupAttr> attrs)
    {
        if (attrs.Count == 0)
        {
            return;
        }

        HashSet<string>? used = null;
        foreach (var a in attrs)
        {
            var valid = ValidKey(a.Key);
            if (!string.Equals(valid, a.Key, StringComparison.Ordinal))
            {
                if (used is null)
                {
                    used = new HashSet<string>(StringComparer.Ordinal);
                    foreach (var b in attrs)
                    {
                        used.Add(JsoupText.Lower(b.Key));
                    }
                }

                while (used.Contains(JsoupText.Lower(valid)))
                {
                    valid = "_" + valid;
                }

                used.Add(JsoupText.Lower(valid));
            }

            sb.Append(' ').Append(valid);
            var collapse = !a.HasVal || ((a.Val.Length == 0 || JsoupText.EqualFold(a.Val, valid)) && BooleanAttrs.Contains(JsoupText.Lower(valid)));
            if (!collapse)
            {
                sb.Append("=\"");
                Escape(sb, a.Val, true);
                sb.Append('"');
            }
        }
    }

    private static bool BadKeyChar(char c)
    {
        return c <= 0x1f || (c >= 0x7f && c <= 0x9f) || c is ' ' or '"' or '\'' or '/' or '=';
    }

    /// <summary>对应 Attribute.getValidKey(key, html)。</summary>
    private static string ValidKey(string key)
    {
        if (key.Length == 0)
        {
            return "_";
        }

        if (!key.Any(BadKeyChar))
        {
            return key;
        }

        var sb = new StringBuilder();
        var inRun = false;
        foreach (var c in key)
        {
            if (BadKeyChar(c))
            {
                if (!inRun)
                {
                    sb.Append('_');
                    inRun = true;
                }

                continue;
            }

            inRun = false;
            sb.Append(c);
        }

        return sb.ToString();
    }

    /// <summary>
    /// 对应 Entities.escape（base 模式、UTF-8）：&amp; &lt; &gt; 与 U+00A0 转义；属性里还转义 "；
    /// 小于 0x20（制表、换行、回车除外）与孤立代理项写成 &amp;#x..;。
    /// </summary>
    private static void Escape(StringBuilder sb, string s, bool inAttr)
    {
        for (var i = 0; i < s.Length; i++)
        {
            var c = s[i];
            switch (c)
            {
                case '&':
                    sb.Append("&amp;");
                    break;
                case '<':
                    sb.Append("&lt;");
                    break;
                case '>':
                    sb.Append("&gt;");
                    break;
                case '"':
                    sb.Append(inAttr ? "&quot;" : "\"");
                    break;
                case '\t':
                case '\n':
                case '\r':
                    sb.Append(c);
                    break;
                case '\u00A0':
                    sb.Append("&nbsp;");
                    break;
                default:
                    if (c < 0x20 || (char.IsSurrogate(c) && !(char.IsHighSurrogate(c) && i + 1 < s.Length && char.IsLowSurrogate(s[i + 1]))))
                    {
                        sb.Append("&#x").Append(((int)c).ToString("x", CultureInfo.InvariantCulture)).Append(';');
                    }
                    else if (char.IsHighSurrogate(c))
                    {
                        sb.Append(c).Append(s[++i]);
                    }
                    else
                    {
                        sb.Append(c);
                    }

                    break;
            }
        }
    }
}
