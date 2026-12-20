namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可见同目录 NOTICE。
// HtmlTreeBuilder：元素栈、活动格式化元素、插入与作用域判断；各插入模式的规则在 JsoupTreeBuilderStates.cs。

internal enum JsoupState : byte
{
    Initial,
    BeforeHtml,
    BeforeHead,
    InHead,
    AfterHead,
    InBody,
    Text,
    InTable,
    InTableText,
    InCaption,
    InColumnGroup,
    InTableBody,
    InRow,
    InCell,
    InTemplate,
    AfterBody,
    InFrameset,
    AfterFrameset,
    AfterAfterBody,
    AfterAfterFrameset,
    Foreign,
}

internal sealed class JsoupNoscript(JsoupNode boundary, JsoupNode? savedForm)
{
    internal JsoupNode Boundary { get; } = boundary;

    internal JsoupNode? SavedForm { get; } = savedForm;
}

internal sealed partial class JsoupTreeBuilder
{
    internal const int MaxAttributes = 512;
    private const int MaxFormattingElements = 512; // 含标记
    private const int MaxUsedFormattingElements = 12;
    private const int MaxDepth = 512; // Parser 默认最大嵌套深度

    private static readonly HashSet<string> Headings = JsoupTags.Set("h1", "h2", "h3", "h4", "h5", "h6");

    // 对应 ForeignNames：SVG 标签与属性的大小写还原
    private static readonly string[] SvgTags =
    [
        "altGlyph", "altGlyphDef", "altGlyphItem", "animateColor", "animateMotion",
        "animateTransform", "clipPath", "feBlend", "feColorMatrix", "feComponentTransfer",
        "feComposite", "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
        "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
        "feGaussianBlur", "feImage", "feMerge", "feMergeNode", "feMorphology",
        "feOffset", "fePointLight", "feSpecularLighting", "feSpotLight", "feTile",
        "feTurbulence", "foreignObject", "glyphRef", "linearGradient", "radialGradient", "textPath",
    ];

    private static readonly string[] SvgAttrs =
    [
        "attributeName", "attributeType", "baseFrequency", "baseProfile", "calcMode",
        "clipPathUnits", "diffuseConstant", "edgeMode", "filterUnits", "glyphRef",
        "gradientTransform", "gradientUnits", "kernelMatrix", "kernelUnitLength", "keyPoints",
        "keySplines", "keyTimes", "lengthAdjust", "limitingConeAngle", "markerHeight",
        "markerUnits", "markerWidth", "maskContentUnits", "maskUnits", "numOctaves",
        "pathLength", "patternContentUnits", "patternTransform", "patternUnits", "pointsAtX",
        "pointsAtY", "pointsAtZ", "preserveAlpha", "preserveAspectRatio", "primitiveUnits",
        "refX", "refY", "repeatCount", "repeatDur", "requiredExtensions",
        "requiredFeatures", "specularConstant", "specularExponent", "spreadMethod", "startOffset",
        "stdDeviation", "stitchTiles", "surfaceScale", "systemLanguage", "tableValues",
        "targetX", "targetY", "textLength", "viewBox", "viewTarget",
        "xChannelSelector", "yChannelSelector", "zoomAndPan",
    ];

    private readonly JsoupTokenizer tk;
    private readonly List<JsoupNode> stack = [];
    private readonly List<JsoupNode?> formatting = []; // null 为作用域标记
    private readonly List<JsoupState> tmplModes = [];
    private readonly List<JsoupToken> pending = []; // 表格里暂存的字符令牌

    private JsoupState state = JsoupState.Initial;
    private JsoupState origState;
    private JsoupNode? headEl;
    private JsoupNode? formEl;
    private JsoupNode? contextEl;
    private JsoupNode? fragRoot;
    private JsoupNoscript? noscript;
    private bool framesetOk = true;
    private bool fosterInserts;
    private bool fragmentParsing;

    private JsoupTreeBuilder(string input)
    {
        Doc = new JsoupNode(JsoupKind.Document);
        tk = new JsoupTokenizer(input, this);
    }

    internal JsoupNode Doc { get; }

    /// <summary>见过自闭合写法的外来标签（Jsoup 的 Tag 在一次解析内共享）。</summary>
    internal HashSet<string> Seen { get; } = new(StringComparer.Ordinal);

    private bool Quirks { get; set; }

    /// <summary>对应 Jsoup.parse(html)：返回 Document 与「见过自闭合」的外来标签集合。</summary>
    internal static (JsoupNode Root, HashSet<string> Seen) ParseDocument(string input)
    {
        var tb = new JsoupTreeBuilder(input);
        tb.Run();
        return (tb.Doc, tb.Seen);
    }

    /// <summary>对应 Jsoup.parseBodyFragment(html)：以 body 为上下文解析，返回装着结果的 body 副本。</summary>
    internal static (JsoupNode Root, HashSet<string> Seen) ParseBodyFragment(string input)
    {
        var tb = new JsoupTreeBuilder(input)
        {
            fragmentParsing = true,
        };
        var ctx = new JsoupNode(JsoupKind.Element) { Name = "body", Norm = "body", Ns = JsoupNs.Html };
        var root = new JsoupNode(JsoupKind.Element) { Name = "html", Norm = "html", Ns = JsoupNs.Html };
        tb.contextEl = ctx;
        tb.fragRoot = root;
        tb.Doc.AppendChild(ctx);
        tb.Push(root);
        tb.ResetInsertionMode();
        tb.Run();
        return (ctx, tb.Seen);
    }

    private void Run()
    {
        while (true)
        {
            var tok = ReadToken();
            Process(tok);
            if (ReferenceEquals(tok, tk.CharPending))
            {
                tok.ResetChar();
            }

            if (tok.Typ == JsoupTokType.Eof)
            {
                return;
            }
        }
    }

    /// <summary>对应 HtmlTreeBuilder#readToken：在逐字符处理空白的插入模式里，先把前导空白单独读出来。</summary>
    private JsoupToken ReadToken()
    {
        if (noscript is null && UseCurrentOrForeignInsert(tk.CharPending))
        {
            switch (state)
            {
                case JsoupState.Initial:
                case JsoupState.BeforeHtml:
                case JsoupState.BeforeHead:
                case JsoupState.InHead:
                case JsoupState.AfterHead:
                case JsoupState.InColumnGroup:
                case JsoupState.AfterBody:
                case JsoupState.AfterAfterBody:
                case JsoupState.AfterAfterFrameset:
                    return tk.ReadWhitespace();
            }
        }

        return tk.Read();
    }

    private bool Process(JsoupToken t)
    {
        if (noscript is not null && state != JsoupState.Text)
        {
            return ProcessNoscriptToken(t);
        }

        if (UseCurrentOrForeignInsert(t))
        {
            return ProcessState(state, t);
        }

        return ProcessState(JsoupState.Foreign, t);
    }

    private void Transition(JsoupState s) => state = s;

    private void MarkInsertionMode() => origState = state;

    private bool ProcessStartTag(string name) => Process(JsoupToken.StartToken(name));

    private bool ProcessEndTag(string name) => Process(JsoupToken.EndToken(name));

    // ----- 栈 -----
    internal bool HasCurrentElement() => stack.Count > 0;

    private JsoupNode CurrentElement() => stack[^1];

    private JsoupNode CurrentElOrDoc() => stack.Count > 0 ? CurrentElement() : Doc;

    private void Push(JsoupNode el) => stack.Add(el);

    private JsoupNode Pop()
    {
        var n = stack[^1];
        stack.RemoveAt(stack.Count - 1);
        return n;
    }

    private bool CurrentElementIs(string name) => stack.Count > 0 && stack[^1].IsHtmlNamed(name);

    private JsoupNode AdjustedCurrentElement()
    {
        if (fragmentParsing && stack.Count == 1 && contextEl is not null)
        {
            return contextEl;
        }

        return CurrentElement();
    }

    internal string CurrentElNs() => AdjustedCurrentElement().Ns;

    private JsoupNode? GetFromStack(string name)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            if (stack[i].IsHtmlNamed(name))
            {
                return stack[i];
            }
        }

        return null;
    }

    private bool OnStack(string name) => GetFromStack(name) is not null;

    private bool OnStackEl(JsoupNode el)
    {
        foreach (var n in stack)
        {
            if (ReferenceEquals(n, el))
            {
                return true;
            }
        }

        return false;
    }

    private bool RemoveFromStack(JsoupNode el)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            if (ReferenceEquals(stack[i], el))
            {
                stack.RemoveAt(i);
                return true;
            }
        }

        return false;
    }

    private JsoupNode? PopStackToClose(string name)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var el = Pop();
            if (el.IsHtmlNamed(name))
            {
                return el;
            }
        }

        return null;
    }

    private void PopStackToCloseSet(HashSet<string> names)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var el = Pop();
            if (el.IsHtml() && names.Contains(el.Norm))
            {
                break;
            }
        }
    }

    private void ClearStackToContext(string a, string b, string? c = null, string? d = null)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var next = stack[i];
            if (next.IsHtml())
            {
                var norm = next.Norm;
                var stop = norm is "html" || string.Equals(norm, a, StringComparison.Ordinal) || string.Equals(norm, b, StringComparison.Ordinal)
                    || string.Equals(norm, c, StringComparison.Ordinal) || string.Equals(norm, d, StringComparison.Ordinal);
                if (stop)
                {
                    break;
                }
            }

            Pop();
        }
    }

    private void ClearStackToTableContext() => ClearStackToContext("table", "template");

    private void ClearStackToTableBodyContext() => ClearStackToContext("tbody", "tfoot", "thead", "template");

    private void ClearStackToTableRowContext() => ClearStackToContext("tr", "template");

    private void InsertOnStackAfter(JsoupNode after, JsoupNode inEl)
    {
        var i = -1;
        for (var j = stack.Count - 1; j >= 0; j--)
        {
            if (ReferenceEquals(stack[j], after))
            {
                i = j;
                break;
            }
        }

        if (i == -1)
        {
            stack.Add(inEl);
            return;
        }

        stack.Insert(i + 1, inEl);
    }

    // ----- 作用域 -----
    private bool InSpecificScope(string target, int boundary)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var el = stack[i];
            if (el.IsHtmlNamed(target))
            {
                return true;
            }

            if ((el.Opts() & boundary) != 0)
            {
                return false;
            }
        }

        return false;
    }

    private bool HasHeadingInScope()
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var el = stack[i];
            if (el.IsHtml() && Headings.Contains(el.Norm))
            {
                return true;
            }

            if ((el.Opts() & JsoupTags.OptScope) != 0)
            {
                return false;
            }
        }

        return false;
    }

    private bool InScope(string name) => InSpecificScope(name, JsoupTags.OptScope);

    private bool InScopeEl(JsoupNode target)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            var el = stack[i];
            if (ReferenceEquals(el, target))
            {
                return true;
            }

            if ((el.Opts() & JsoupTags.OptScope) != 0)
            {
                return false;
            }
        }

        return false;
    }

    private bool InListItemScope(string name) => InSpecificScope(name, JsoupTags.OptScope | JsoupTags.OptListScope);

    private bool InButtonScope(string name) => InSpecificScope(name, JsoupTags.OptScope | JsoupTags.OptButtonScope);

    private bool InTableScope(string name) => InSpecificScope(name, JsoupTags.OptTableScope);

    // ----- 隐含结束标签 -----
    private void GenerateImpliedEndTagsExcept(string? exclude)
    {
        while (HasCurrentElement() && (CurrentElement().Opts() & JsoupTags.OptImpliedEnd) != 0)
        {
            if (!string.IsNullOrEmpty(exclude) && CurrentElementIs(exclude))
            {
                break;
            }

            Pop();
        }
    }

    private void GenerateImpliedEndTags() => GenerateImpliedEndTagsThorough(false);

    private void GenerateImpliedEndTagsThorough(bool thorough)
    {
        var opt = thorough ? JsoupTags.OptThorough : JsoupTags.OptImpliedEnd;
        while (HasCurrentElement() && (CurrentElement().Opts() & opt) != 0)
        {
            Pop();
        }
    }

    private void CloseElement(string name)
    {
        GenerateImpliedEndTagsExcept(name);
        PopStackToClose(name);
    }

    private static bool IsSpecial(JsoupNode el) => (el.Opts() & JsoupTags.OptSpecial) != 0;

    // ----- 元素与节点的创建、插入 -----
    private static string ForeignTagName(string name, string ns)
    {
        if (string.Equals(ns, JsoupNs.Svg, StringComparison.Ordinal))
        {
            foreach (var s in SvgTags)
            {
                if (JsoupText.EqualFold(s, name))
                {
                    return s;
                }
            }
        }

        return JsoupText.Lower(name);
    }

    private static string ForeignAttrName(string key, string ns)
    {
        if (string.Equals(ns, JsoupNs.Svg, StringComparison.Ordinal))
        {
            foreach (var s in SvgAttrs)
            {
                if (JsoupText.EqualFold(s, key))
                {
                    return s;
                }
            }
        }
        else if (string.Equals(ns, JsoupNs.Math, StringComparison.Ordinal) && JsoupText.EqualFold(key, "definitionURL"))
        {
            return "definitionURL";
        }

        return JsoupText.Lower(key);
    }

    /// <summary>对应 HtmlTreeBuilder#createElementFor：规范化属性名并按首个胜出去重。</summary>
    private static JsoupNode CreateElementFor(JsoupToken start, string ns)
    {
        var el = new JsoupNode(JsoupKind.Element) { Ns = ns };
        if (string.Equals(ns, JsoupNs.Html, StringComparison.Ordinal))
        {
            el.Name = start.Norm;
            el.Norm = start.Norm;
        }
        else
        {
            el.Name = start.Name.Val();
            el.Norm = start.Norm;
        }

        if (start.Attrs.Count > 0)
        {
            var html = string.Equals(ns, JsoupNs.Html, StringComparison.Ordinal);
            var outList = new List<JsoupAttr>(start.Attrs.Count);
            foreach (var a0 in start.Attrs)
            {
                var a = a0 with { Key = html ? JsoupText.Lower(a0.Key) : ForeignAttrName(a0.Key, ns) };
                var dup = false;
                foreach (var b in outList)
                {
                    if (JsoupText.EqualFold(a.Key, b.Key))
                    {
                        dup = true;
                        break;
                    }
                }

                if (!dup)
                {
                    outList.Add(a);
                }
            }

            el.Attrs = outList;
        }

        return el;
    }

    private void DoInsertElement(JsoupNode el)
    {
        // enforceStackDepthLimit：达到最大深度时先弹出最深的元素
        while (stack.Count >= MaxDepth)
        {
            var trimmed = Pop();
            OnStackPrunedForDepth(trimmed);
        }

        InsertNode(el, CurrentElOrDoc());
        Push(el);
    }

    private void OnStackPrunedForDepth(JsoupNode el)
    {
        if (ReferenceEquals(el, headEl))
        {
            headEl = null;
        }

        if (ReferenceEquals(el, formEl))
        {
            formEl = null;
        }

        RemoveFromActiveFormattingElements(el);
        if (string.Equals(el.Norm, "template", StringComparison.Ordinal))
        {
            ClearFormattingElementsToLastMarker();
            if (tmplModes.Count > 0)
            {
                PopTemplateMode();
            }

            ResetInsertionMode();
        }
        else if (noscript is not null && ReferenceEquals(el, noscript.Boundary))
        {
            RestoreNoscriptState();
        }
    }

    private void MarkSeenSelfClose(JsoupNode el)
    {
        if (!string.Equals(el.Ns, JsoupNs.Html, StringComparison.Ordinal))
        {
            Seen.Add(el.Ns + ":" + el.Name);
        }
    }

    private JsoupNode InsertElementFor(JsoupToken start)
    {
        var el = CreateElementFor(start, JsoupNs.Html);
        DoInsertElement(el);
        if (start.SelfClosing)
        {
            MarkSeenSelfClose(el);
        }

        if (JsoupTags.VoidTags.Contains(el.Norm))
        {
            Pop();
        }

        return el;
    }

    private JsoupNode InsertForeignElementFor(JsoupToken start, string ns)
    {
        start.SetName(ForeignTagName(start.Name.Val(), ns));
        var el = CreateElementFor(start, ns);
        DoInsertElement(el);
        if (start.SelfClosing)
        {
            MarkSeenSelfClose(el);
            Pop();
        }

        return el;
    }

    private JsoupNode InsertEmptyElementFor(JsoupToken start)
    {
        var el = CreateElementFor(start, JsoupNs.Html);
        DoInsertElement(el);
        Pop();
        return el;
    }

    private JsoupNode InsertFormElement(JsoupToken start, bool onStack)
    {
        var el = CreateElementFor(start, JsoupNs.Html);
        if (!IsParsingTemplateContents())
        {
            formEl = el;
        }

        DoInsertElement(el);
        if (!onStack)
        {
            Pop();
        }

        return el;
    }

    /// <summary>解析器内部的 html 根只用于树构建，片段内容属于 context 副本。</summary>
    private JsoupNode InsertionTarget(JsoupNode target)
    {
        if (ReferenceEquals(target, fragRoot) && contextEl is not null)
        {
            return contextEl;
        }

        return target;
    }

    private static bool IsFosterTarget(JsoupNode target) => target.IsHtml() && TableFoster.Contains(target.Norm);

    private void InsertNode(JsoupNode n, JsoupNode target)
    {
        if (fosterInserts && IsFosterTarget(target))
        {
            InsertInFosterParent(n);
        }
        else
        {
            InsertionTarget(target).AppendChild(n);
        }
    }

    private void InsertInFosterParent(JsoupNode n)
    {
        for (var pos = stack.Count - 1; pos >= 0; pos--)
        {
            var el = stack[pos];
            if (el.IsHtmlNamed("template"))
            {
                el.AppendChild(n);
                return;
            }

            if (el.IsHtmlNamed("table"))
            {
                if (el.Parent is not null)
                {
                    el.Before(n);
                }
                else
                {
                    InsertionTarget(stack[pos - 1]).AppendChild(n);
                }

                return;
            }
        }

        InsertionTarget(stack[0]).AppendChild(n);
    }

    /// <summary>把节点移到 adoption agency 的插入位置。</summary>
    private void InsertAdopted(JsoupNode n, JsoupNode target)
    {
        if (fosterInserts && IsFosterTarget(target))
        {
            for (var pos = stack.Count - 1; pos >= 0; pos--)
            {
                var el = stack[pos];
                if (el.IsHtmlNamed("template"))
                {
                    InsertAdoptedAt(n, el, null);
                    return;
                }

                if (el.IsHtmlNamed("table"))
                {
                    if (el.Parent is not null)
                    {
                        InsertAdoptedAt(n, el.Parent, el);
                    }
                    else
                    {
                        InsertAdoptedAt(n, InsertionTarget(stack[pos - 1]), null);
                    }

                    return;
                }
            }

            target = stack[0];
        }

        InsertAdoptedAt(n, InsertionTarget(target), null);
    }

    private static void InsertAdoptedAt(JsoupNode n, JsoupNode parent, JsoupNode? before)
    {
        if (n.Parent is not null)
        {
            n.Detach();
        }

        if (n.Parent is not null || (before is not null && !ReferenceEquals(before.Parent, parent)))
        {
            return;
        }

        if (parent.Kind == JsoupKind.Document && ChildElementCount(parent) != 0)
        {
            return;
        }

        for (var a = parent; a is not null; a = a.Parent)
        {
            if (ReferenceEquals(a, n))
            {
                return;
            }
        }

        if (before is null)
        {
            parent.AppendChild(n);
        }
        else
        {
            before.Before(n);
        }
    }

    private static int ChildElementCount(JsoupNode n)
    {
        var c = 0;
        foreach (var ch in n.Children)
        {
            if (ch.Kind == JsoupKind.Element)
            {
                c++;
            }
        }

        return c;
    }

    private void InsertCommentNode(JsoupToken t) => InsertCommentNodeTo(t, CurrentElOrDoc());

    private void InsertCommentNodeTo(JsoupToken t, JsoupNode target)
    {
        JsoupNode n;
        if (t.IsPi)
        {
            n = new JsoupNode(JsoupKind.ProcessingInstruction) { Target = t.Target.Val(), Data = t.Data.Val() };
        }
        else
        {
            n = new JsoupNode(JsoupKind.Comment) { Data = t.Data.Val() };
        }

        InsertionTarget(target).AppendChild(n);
    }

    private void InsertCharacterNode(JsoupToken t) => InsertCharacterNodeR(t, false);

    private void InsertCharacterNodeR(JsoupToken t, bool replace)
    {
        t.NormalizeNulls(replace);
        if (t.Data.IsEmpty)
        {
            return;
        }

        var target = CurrentElOrDoc();
        var n = CreateCharacterNode(t, InsertionTarget(target));
        InsertNode(n, target);
    }

    private void InsertCharacterToElement(JsoupToken t, JsoupNode el)
    {
        var target = InsertionTarget(el);
        var n = CreateCharacterNode(t, target);
        target.AppendChild(n);
    }

    private static JsoupNode CreateCharacterNode(JsoupToken t, JsoupNode target)
    {
        var data = t.Data.Val();
        if (t.IsCData)
        {
            return new JsoupNode(JsoupKind.CData) { Data = data };
        }

        if (target.IsDataTag())
        {
            return new JsoupNode(JsoupKind.Data) { Data = data };
        }

        return new JsoupNode(JsoupKind.Text) { Data = data };
    }

    // ----- 前景/外来内容分派 -----
    private static bool IsMathmlTextIntegration(JsoupNode el)
    {
        return string.Equals(el.Ns, JsoupNs.Math, StringComparison.Ordinal) && el.Norm is "mi" or "mn" or "mo" or "ms" or "mtext";
    }

    private static bool IsHtmlIntegration(JsoupNode el)
    {
        if (string.Equals(el.Ns, JsoupNs.Math, StringComparison.Ordinal) && string.Equals(el.Norm, "annotation-xml", StringComparison.Ordinal))
        {
            var enc = JsoupText.Lower(el.AttrOf("encoding"));
            if (enc is "text/html" or "application/xhtml+xml")
            {
                return true;
            }
        }

        return string.Equals(el.Ns, JsoupNs.Svg, StringComparison.Ordinal) && el.Name is "desc" or "foreignObject" or "title";
    }

    private bool UseCurrentOrForeignInsert(JsoupToken t)
    {
        if (stack.Count == 0)
        {
            return true;
        }

        var el = AdjustedCurrentElement();
        if (string.Equals(el.Ns, JsoupNs.Html, StringComparison.Ordinal))
        {
            return true;
        }

        if (IsMathmlTextIntegration(el))
        {
            if (t.IsStartTag && t.Norm is not ("mglyph" or "malignmark"))
            {
                return true;
            }

            if (t.IsCharacter)
            {
                return true;
            }
        }

        if (string.Equals(el.Ns, JsoupNs.Math, StringComparison.Ordinal) && string.Equals(el.Norm, "annotation-xml", StringComparison.Ordinal)
            && t.IsStartTag && string.Equals(t.Norm, "svg", StringComparison.Ordinal))
        {
            return true;
        }

        if (IsHtmlIntegration(el) && (t.IsStartTag || t.IsCharacter))
        {
            return true;
        }

        return t.IsEof;
    }

    // ----- 重置插入模式 -----
    private bool ResetInsertionMode()
    {
        var orig = state;
        if (stack.Count == 0)
        {
            Transition(JsoupState.InBody);
        }

        for (var pos = stack.Count - 1; pos >= 0; pos--)
        {
            var last = pos == 0;
            JsoupNode? node = stack[pos];
            if (last && fragmentParsing)
            {
                node = contextEl;
            }

            var name = node is not null && node.IsHtml() ? node.Norm : "";
            switch (name)
            {
                case "td":
                case "th":
                    if (!last)
                    {
                        Transition(JsoupState.InCell);
                        return state != orig;
                    }

                    break;
                case "tr":
                    Transition(JsoupState.InRow);
                    return state != orig;
                case "tbody":
                case "thead":
                case "tfoot":
                    Transition(JsoupState.InTableBody);
                    return state != orig;
                case "caption":
                    Transition(JsoupState.InCaption);
                    return state != orig;
                case "colgroup":
                    Transition(JsoupState.InColumnGroup);
                    return state != orig;
                case "table":
                    Transition(JsoupState.InTable);
                    return state != orig;
                case "template":
                    Transition(CurrentTemplateMode());
                    return state != orig;
                case "head":
                    if (!last)
                    {
                        Transition(JsoupState.InHead);
                        return state != orig;
                    }

                    break;
                case "body":
                    Transition(JsoupState.InBody);
                    return state != orig;
                case "frameset":
                    Transition(JsoupState.InFrameset);
                    return state != orig;
                case "html":
                    Transition(headEl is null ? JsoupState.BeforeHead : JsoupState.AfterHead);
                    return state != orig;
            }

            if (last)
            {
                Transition(JsoupState.InBody);
                break;
            }
        }

        return state != orig;
    }

    /// <summary>对应 HtmlTreeBuilder#resetBody：AfterBody 之后又来内容时，把 body 放回栈并回到 InBody。</summary>
    private void ResetBody()
    {
        if (!OnStack("body"))
        {
            var b = FindBody(Doc);
            if (b is not null)
            {
                Push(b);
            }
        }

        Transition(JsoupState.InBody);
    }

    private static JsoupNode? FindBody(JsoupNode root)
    {
        // 先序（文档顺序）查找第一个 body 元素；用显式栈，避免深嵌套时递归
        var work = new Stack<JsoupNode>();
        work.Push(root);
        while (work.Count > 0)
        {
            var n = work.Pop();
            for (var i = n.Children.Count - 1; i >= 0; i--)
            {
                // 逆序入栈，先序出栈；元素之外的节点没有子节点
                if (n.Children[i].Kind == JsoupKind.Element)
                {
                    work.Push(n.Children[i]);
                }
            }

            if (n.Kind == JsoupKind.Element && string.Equals(n.Norm, "body", StringComparison.Ordinal))
            {
                return n;
            }
        }

        return null;
    }

    private bool FragmentContextIs(string name)
    {
        return fragmentParsing && contextEl is not null && contextEl.IsHtmlNamed(name);
    }

    private bool IsParsingTemplateContents() => OnStack("template") || FragmentContextIs("template");

    // ----- 活动格式化元素 -----
    private JsoupNode? LastFormattingElement() => formatting.Count > 0 ? formatting[^1] : null;

    private JsoupNode? RemoveLastFormattingElement()
    {
        if (formatting.Count == 0)
        {
            return null;
        }

        var el = formatting[^1];
        formatting.RemoveAt(formatting.Count - 1);
        return el;
    }

    private void AddFormattingElement(int pos, JsoupNode? el)
    {
        formatting.Insert(pos, el);
        if (formatting.Count > MaxFormattingElements)
        {
            formatting.RemoveAt(0);
        }
    }

    private void PushActiveFormattingElements(JsoupNode inEl)
    {
        CheckActiveFormattingElements(inEl);
        AddFormattingElement(formatting.Count, inEl);
    }

    private void InsertMarkerToFormattingElements() => AddFormattingElement(formatting.Count, null);

    private int IndexInFormatting(JsoupNode el)
    {
        for (var i = 0; i < formatting.Count; i++)
        {
            if (ReferenceEquals(formatting[i], el))
            {
                return i;
            }
        }

        return -1;
    }

    private void ReplaceFormattingElement(JsoupNode outEl, JsoupNode inEl, JsoupNode bookmark)
    {
        var pos = IndexInFormatting(bookmark);
        if (pos == -1)
        {
            RemoveFromActiveFormattingElements(outEl);
            AddFormattingElement(formatting.Count, inEl);
        }
        else if (ReferenceEquals(bookmark, outEl))
        {
            formatting[pos] = inEl;
        }
        else
        {
            RemoveFromActiveFormattingElements(outEl);
            AddFormattingElement(IndexInFormatting(bookmark) + 1, inEl);
        }
    }

    private static bool SameAttrs(List<JsoupAttr> a, List<JsoupAttr> b)
    {
        if (a.Count != b.Count)
        {
            return false;
        }

        foreach (var x in a)
        {
            var here = 0;
            var there = 0;
            foreach (var y in a)
            {
                if (x == y)
                {
                    here++;
                }
            }

            foreach (var y in b)
            {
                if (x == y)
                {
                    there++;
                }
            }

            if (here != there)
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>对应 Noah's Ark 子句：同名同属性的格式化元素最多留三个。</summary>
    private void CheckActiveFormattingElements(JsoupNode inEl)
    {
        var numSeen = 0;
        var size = formatting.Count - 1;
        var ceil = Math.Max(size - MaxUsedFormattingElements, 0);
        for (var pos = size; pos >= ceil; pos--)
        {
            var el = formatting[pos];
            if (el is null)
            {
                break;
            }

            if (string.Equals(inEl.Norm, el.Norm, StringComparison.Ordinal) && SameAttrs(inEl.Attrs, el.Attrs))
            {
                numSeen++;
            }

            if (numSeen == 3)
            {
                formatting.RemoveAt(pos);
                break;
            }
        }
    }

    private static JsoupNode RecreateElement(JsoupNode src)
    {
        return new JsoupNode(JsoupKind.Element)
        {
            Name = src.Name,
            Norm = src.Norm,
            Ns = src.Ns,
            Attrs = [.. src.Attrs],
        };
    }

    private void ReconstructFormattingElements()
    {
        var last = LastFormattingElement();
        if (last is null || OnStackEl(last))
        {
            return;
        }

        JsoupNode? entry = last;
        var size = formatting.Count;
        var ceil = Math.Max(size - MaxUsedFormattingElements, 0);
        var pos = size - 1;
        var skip = false;
        while (true)
        {
            if (pos == ceil)
            {
                skip = true;
                break;
            }

            pos--;
            entry = formatting[pos];
            if (entry is null || OnStackEl(entry))
            {
                break;
            }
        }

        while (true)
        {
            if (!skip)
            {
                pos++;
                entry = formatting[pos];
            }

            skip = false;
            var newEl = RecreateElement(entry!);
            DoInsertElement(newEl);
            formatting[pos] = newEl;
            if (pos == size - 1)
            {
                break;
            }
        }
    }

    private void ClearFormattingElementsToLastMarker()
    {
        while (formatting.Count > 0)
        {
            if (RemoveLastFormattingElement() is null)
            {
                break;
            }
        }
    }

    private void RemoveFromActiveFormattingElements(JsoupNode el)
    {
        for (var pos = formatting.Count - 1; pos >= 0; pos--)
        {
            if (ReferenceEquals(formatting[pos], el))
            {
                formatting.RemoveAt(pos);
                break;
            }
        }
    }

    private bool IsInActiveFormattingElements(JsoupNode el) => IndexInFormatting(el) >= 0;

    private JsoupNode? GetActiveFormattingElement(string name)
    {
        for (var pos = formatting.Count - 1; pos >= 0; pos--)
        {
            var next = formatting[pos];
            if (next is null)
            {
                break;
            }

            if (string.Equals(next.Norm, name, StringComparison.Ordinal))
            {
                return next;
            }
        }

        return null;
    }

    private void ReplaceActiveFormattingElement(JsoupNode outEl, JsoupNode inEl)
    {
        for (var i = formatting.Count - 1; i >= 0; i--)
        {
            if (ReferenceEquals(formatting[i], outEl))
            {
                formatting[i] = inEl;
                return;
            }
        }
    }

    // ----- 模板插入模式 -----
    private void PushTemplateMode(JsoupState s) => tmplModes.Add(s);

    private void PopTemplateMode()
    {
        if (tmplModes.Count > 0)
        {
            tmplModes.RemoveAt(tmplModes.Count - 1);
        }
    }

    private JsoupState CurrentTemplateMode() => tmplModes[^1];

    // ----- noscript：作为普通标记解析的「岛」 -----
    private void StartNoscript(JsoupToken start)
    {
        var boundary = InsertElementFor(start);
        EnterNoscript(boundary);
    }

    private void EnterNoscript(JsoupNode boundary)
    {
        noscript = new JsoupNoscript(boundary, formEl);
        formEl = null;
    }

    private void RestoreNoscriptState()
    {
        formEl = noscript!.SavedForm;
        noscript = null;
    }

    private bool InNoscriptScope(string name)
    {
        if (noscript is null)
        {
            return false;
        }

        for (var pos = stack.Count - 1; pos >= 0; pos--)
        {
            var el = stack[pos];
            if (ReferenceEquals(el, noscript.Boundary))
            {
                return false;
            }

            if (string.Equals(el.Norm, name, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    private void EndNoscript()
    {
        var boundary = -1;
        for (var pos = stack.Count - 1; pos >= 0; pos--)
        {
            if (ReferenceEquals(stack[pos], noscript!.Boundary))
            {
                boundary = pos;
                break;
            }
        }

        if (boundary == -1)
        {
            RestoreNoscriptState();
            return;
        }

        while (stack.Count > boundary)
        {
            Pop();
        }

        RestoreNoscriptState();
    }

    private static bool TextState(string norm, string ns, out JsoupTs st)
    {
        if (string.Equals(ns, JsoupNs.Html, StringComparison.Ordinal))
        {
            if (JsoupTags.RcdataTags.Contains(norm))
            {
                st = JsoupTs.Rcdata;
                return true;
            }

            if (JsoupTags.DataTags.Contains(norm))
            {
                st = JsoupTs.Rawtext;
                return true;
            }
        }
        else if (string.Equals(ns, JsoupNs.Svg, StringComparison.Ordinal) && string.Equals(norm, "script", StringComparison.Ordinal))
        {
            st = JsoupTs.Rawtext;
            return true;
        }

        st = JsoupTs.Data;
        return false;
    }

    private bool ProcessNoscriptToken(JsoupToken t)
    {
        switch (t.Typ)
        {
            case JsoupTokType.Start:
                return InsertNoscriptStartTag(t);
            case JsoupTokType.End:
                return CloseNoscriptEndTag(t);
            case JsoupTokType.Comment:
                InsertCommentNode(t);
                return true;
            case JsoupTokType.Char:
                InsertCharacterNode(t);
                if (!JsoupText.IsBlank(t.CharData()))
                {
                    framesetOk = false;
                }

                return true;
            case JsoupTokType.Doctype:
                return false;
            default: // EOF
                EndNoscript();
                return Process(t);
        }
    }

    private bool InsertNoscriptStartTag(JsoupToken start)
    {
        var hasText = TextState(start.Norm, JsoupNs.Html, out var textState);
        var el = InsertElementFor(start);
        if (hasText)
        {
            if (start.SelfClosing)
            {
                if (ReferenceEquals(CurrentElement(), el))
                {
                    Pop();
                }
            }
            else
            {
                tk.Transition(textState);
                MarkInsertionMode();
                Transition(JsoupState.Text);
            }
        }

        framesetOk = false;
        return true;
    }

    private bool CloseNoscriptEndTag(JsoupToken end)
    {
        var name = end.Norm;
        if (string.Equals(name, "noscript", StringComparison.Ordinal) && !ReferenceEquals(noscript!.Boundary, fragRoot))
        {
            EndNoscript();
            return true;
        }

        if (!InNoscriptScope(name))
        {
            return false;
        }

        PopStackToClose(name);
        return true;
    }

    /// <summary>对应 HtmlTreeBuilder#processWithFosterInserts：用 InBody 规则处理并开启 foster parenting。</summary>
    private void ProcessWithFosterInserts(JsoupToken t)
    {
        var prev = fosterInserts;
        fosterInserts = true;
        ProcessState(JsoupState.InBody, t);
        fosterInserts = prev;
    }

    private void HandleTextState(JsoupToken start, JsoupTs st, bool has)
    {
        if (has)
        {
            tk.Transition(st);
        }

        MarkInsertionMode();
        Transition(JsoupState.Text);
        InsertElementFor(start);
    }

    /// <summary>对应 HtmlTreeBuilderState#mergeAttributes：html、body 重复开始标签的属性并入已有元素（用未规范化的原始属性名）。</summary>
    private static void MergeAttributes(JsoupToken src, JsoupNode dest)
    {
        if (!src.HasAttributes)
        {
            return;
        }

        foreach (var a in src.Attrs)
        {
            if (dest.Attrs.Count >= MaxAttributes)
            {
                break;
            }

            if (!dest.HasAttr(a.Key))
            {
                // Attributes.put(Attribute) 以 getValue()（null 变为 ""）写入，无参数属性在这里变成 attr=""
                dest.Attrs.Add(a with { HasVal = true });
            }
        }
    }
}
