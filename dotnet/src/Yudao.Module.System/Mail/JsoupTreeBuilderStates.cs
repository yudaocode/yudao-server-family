using System.Text;

namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可见同目录 NOTICE。
// HtmlTreeBuilderState：各插入模式对令牌的处理，返回值为 Jsoup 的「是否处理」布尔值。

internal sealed partial class JsoupTreeBuilder
{
    private static readonly HashSet<string> BeforeHtmlToHead = JsoupTags.Set("body", "br", "head", "html");
    private static readonly HashSet<string> InHeadEmpty = JsoupTags.Set("base", "basefont", "bgsound", "link");
    private static readonly HashSet<string> InHeadEnd = JsoupTags.Set("body", "br", "html");
    private static readonly HashSet<string> AfterHeadBody = JsoupTags.Set("body", "br", "html");
    private static readonly HashSet<string> InBodyStartToHead = JsoupTags.Set("base", "basefont", "bgsound", "link", "meta", "noframes", "script", "style", "template", "title");

    private static readonly HashSet<string> InBodyStartPClosers = JsoupTags.Set(
        "address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div", "dl",
        "fieldset", "figcaption", "figure", "footer", "header", "hgroup", "main", "menu", "nav", "ol", "p", "search",
        "section", "summary", "ul");

    private static readonly HashSet<string> LiBreakers = JsoupTags.Set("address", "div", "p");
    private static readonly HashSet<string> DdDt = JsoupTags.Set("dd", "dt");
    private static readonly HashSet<string> Applets = JsoupTags.Set("applet", "marquee", "object");
    private static readonly HashSet<string> MediaTags = JsoupTags.Set("param", "source", "track");
    private static readonly HashSet<string> InBodyStartDrop = JsoupTags.Set("caption", "col", "colgroup", "frame", "head", "tbody", "td", "tfoot", "th", "thead", "tr");

    private static readonly HashSet<string> InBodyEndClosers = JsoupTags.Set(
        "address", "article", "aside", "blockquote", "button", "center", "details", "dialog", "dir",
        "div", "dl", "fieldset", "figcaption", "figure", "footer", "header", "hgroup", "listing", "main", "menu", "nav",
        "ol", "pre", "search", "section", "select", "summary", "ul");

    private static readonly HashSet<string> AdoptionFormatters = JsoupTags.Set("a", "b", "big", "code", "em", "font", "i", "nobr", "s", "small", "strike", "strong", "tt", "u");
    private static readonly HashSet<string> TableToBody = JsoupTags.Set("tbody", "tfoot", "thead");
    private static readonly HashSet<string> TableAddBody = JsoupTags.Set("td", "th", "tr");
    private static readonly HashSet<string> TableToHead = JsoupTags.Set("script", "style", "template");
    private static readonly HashSet<string> CellNames = JsoupTags.Set("td", "th");
    private static readonly HashSet<string> CellBody = JsoupTags.Set("body", "caption", "col", "colgroup", "html");
    private static readonly HashSet<string> CellTable = JsoupTags.Set("table", "tbody", "tfoot", "thead", "tr");
    private static readonly HashSet<string> CellCol = JsoupTags.Set("caption", "col", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr");
    private static readonly HashSet<string> TableEndErr = JsoupTags.Set("body", "caption", "col", "colgroup", "html", "tbody", "td", "tfoot", "th", "thead", "tr");
    private static readonly HashSet<string> TableFoster = JsoupTags.Set("table", "tbody", "tfoot", "thead", "tr");
    private static readonly HashSet<string> TableBodyExit = JsoupTags.Set("caption", "col", "colgroup", "tbody", "tfoot", "thead");
    private static readonly HashSet<string> TableBodyEndIgnore = JsoupTags.Set("body", "caption", "col", "colgroup", "html", "td", "th", "tr");
    private static readonly HashSet<string> RowMissing = JsoupTags.Set("caption", "col", "colgroup", "tbody", "tfoot", "thead", "tr");
    private static readonly HashSet<string> RowIgnore = JsoupTags.Set("body", "caption", "col", "colgroup", "html", "td", "th");
    private static readonly HashSet<string> TableEndIgnore = JsoupTags.Set("tbody", "tfoot", "thead");
    private static readonly HashSet<string> CaptionIgnore = JsoupTags.Set("body", "col", "colgroup", "html", "tbody", "td", "tfoot", "th", "thead", "tr");
    private static readonly HashSet<string> TemplateToHead = JsoupTags.Set("base", "basefont", "bgsound", "link", "meta", "noframes", "script", "style", "template", "title");
    private static readonly HashSet<string> TemplateToTable = JsoupTags.Set("caption", "colgroup", "tbody", "tfoot", "thead");

    private static readonly HashSet<string> ForeignToHtml = JsoupTags.Set(
        "b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt", "em",
        "embed", "h1", "h2", "h3", "h4", "h5", "h6", "head", "hr", "i", "img", "li", "listing", "menu", "meta", "nobr",
        "ol", "p", "pre", "ruby", "s", "small", "span", "strike", "strong", "sub", "sup", "table", "tt", "u", "ul", "var");

    private static bool IsWhitespaceToken(JsoupToken t) => t.IsCharacter && JsoupText.IsBlank(t.CharData());

    private bool CurrentElementIsNs(string name, string ns)
    {
        if (!HasCurrentElement())
        {
            return false;
        }

        var c = CurrentElement();
        return string.Equals(c.Norm, name, StringComparison.Ordinal) && string.Equals(c.Ns, ns, StringComparison.Ordinal);
    }

    private void PopStackToCloseAnyNamespace(string name)
    {
        for (var i = stack.Count - 1; i >= 0; i--)
        {
            if (string.Equals(Pop().Norm, name, StringComparison.Ordinal))
            {
                return;
            }
        }
    }

    private bool ProcessState(JsoupState st, JsoupToken t)
    {
        return st switch
        {
            JsoupState.Initial => SInitial(t),
            JsoupState.BeforeHtml => SBeforeHtml(t),
            JsoupState.BeforeHead => SBeforeHead(t),
            JsoupState.InHead => SInHead(t),
            JsoupState.AfterHead => SAfterHead(t),
            JsoupState.InBody => SInBody(t),
            JsoupState.Text => SText(t),
            JsoupState.InTable => SInTable(t),
            JsoupState.InTableText => SInTableText(t),
            JsoupState.InCaption => SInCaption(t),
            JsoupState.InColumnGroup => SInColumnGroup(t),
            JsoupState.InTableBody => SInTableBody(t),
            JsoupState.InRow => SInRow(t),
            JsoupState.InCell => SInCell(t),
            JsoupState.InTemplate => SInTemplate(t),
            JsoupState.AfterBody => SAfterBody(t),
            JsoupState.InFrameset => SInFrameset(t),
            JsoupState.AfterFrameset => SAfterFrameset(t),
            JsoupState.AfterAfterBody => SAfterAfterBody(t),
            JsoupState.AfterAfterFrameset => SAfterAfterFrameset(t),
            _ => SForeign(t),
        };
    }

    private bool SInitial(JsoupToken t)
    {
        if (IsWhitespaceToken(t))
        {
            return true;
        }

        if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (t.IsDoctype)
        {
            var name = JsoupText.Lower(t.DtName.Val());
            var n = new JsoupNode(JsoupKind.Doctype) { DtName = name, PubSys = t.PubSys, PublicId = t.PubId.Val(), SystemId = t.SysId.Val() };
            Doc.AppendChild(n);
            if (t.ForceQuirks || !string.Equals(name, "html", StringComparison.Ordinal) || JsoupText.EqualFold(n.PublicId, "HTML"))
            {
                Quirks = true;
            }

            Transition(JsoupState.BeforeHtml);
        }
        else
        {
            Quirks = true;
            Transition(JsoupState.BeforeHtml);
            return Process(t);
        }

        return true;
    }

    private bool SBeforeHtml(JsoupToken t)
    {
        if (t.IsDoctype)
        {
            return false;
        }

        if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (IsWhitespaceToken(t))
        {
            InsertCharacterNode(t); // 超出规范：保留空白
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            InsertElementFor(t);
            Transition(JsoupState.BeforeHead);
        }
        else if (t.IsEndTag && BeforeHtmlToHead.Contains(t.Norm))
        {
            return AnythingElse();
        }
        else if (t.IsEndTag)
        {
            return false;
        }
        else
        {
            return AnythingElse();
        }

        return true;

        bool AnythingElse()
        {
            ProcessStartTag("html");
            Transition(JsoupState.BeforeHead);
            return Process(t);
        }
    }

    private bool SBeforeHead(JsoupToken t)
    {
        if (IsWhitespaceToken(t))
        {
            InsertCharacterNode(t); // 超出规范：保留空白
        }
        else if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (t.IsDoctype)
        {
            return false;
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            return ProcessState(JsoupState.InBody, t);
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "head", StringComparison.Ordinal))
        {
            var head = InsertElementFor(t);
            headEl = head;
            Transition(JsoupState.InHead);
        }
        else if (t.IsEndTag && BeforeHtmlToHead.Contains(t.Norm))
        {
            ProcessStartTag("head");
            return Process(t);
        }
        else if (t.IsEndTag)
        {
            return false;
        }
        else
        {
            ProcessStartTag("head");
            return Process(t);
        }

        return true;
    }

    private bool SInHead(JsoupToken t)
    {
        if (IsWhitespaceToken(t))
        {
            InsertCharacterNode(t); // 超出规范：保留空白
            return true;
        }

        switch (t.Typ)
        {
            case JsoupTokType.Comment:
                InsertCommentNode(t);
                break;
            case JsoupTokType.Doctype:
                return false;
            case JsoupTokType.Start:
                {
                    var name = t.Norm;
                    if (string.Equals(name, "html", StringComparison.Ordinal))
                    {
                        return ProcessState(JsoupState.InBody, t);
                    }

                    if (InHeadEmpty.Contains(name) || string.Equals(name, "meta", StringComparison.Ordinal))
                    {
                        InsertEmptyElementFor(t);
                    }
                    else if (string.Equals(name, "title", StringComparison.Ordinal))
                    {
                        var ok = TextState(name, JsoupNs.Html, out var st);
                        HandleTextState(t, st, ok);
                    }
                    else if (name is "noframes" or "style")
                    {
                        var ok = TextState(name, JsoupNs.Html, out var st);
                        HandleTextState(t, st, ok);
                    }
                    else if (string.Equals(name, "noscript", StringComparison.Ordinal))
                    {
                        StartNoscript(t);
                    }
                    else if (string.Equals(name, "script", StringComparison.Ordinal))
                    {
                        HandleTextState(t, JsoupTs.ScriptData, true);
                    }
                    else if (string.Equals(name, "head", StringComparison.Ordinal))
                    {
                        return false;
                    }
                    else if (string.Equals(name, "template", StringComparison.Ordinal))
                    {
                        InsertElementFor(t);
                        InsertMarkerToFormattingElements();
                        framesetOk = false;
                        Transition(JsoupState.InTemplate);
                        PushTemplateMode(JsoupState.InTemplate);
                    }
                    else
                    {
                        return AnythingElse();
                    }

                    break;
                }

            case JsoupTokType.End:
                {
                    var name = t.Norm;
                    if (string.Equals(name, "head", StringComparison.Ordinal))
                    {
                        Pop();
                        Transition(JsoupState.AfterHead);
                    }
                    else if (InHeadEnd.Contains(name))
                    {
                        return AnythingElse();
                    }
                    else if (string.Equals(name, "template", StringComparison.Ordinal))
                    {
                        if (OnStack(name))
                        {
                            GenerateImpliedEndTagsThorough(true);
                            PopStackToClose(name);
                            ClearFormattingElementsToLastMarker();
                            PopTemplateMode();
                            ResetInsertionMode();
                        }
                    }
                    else
                    {
                        return false;
                    }

                    break;
                }

            default:
                return AnythingElse();
        }

        return true;

        bool AnythingElse()
        {
            ProcessEndTag("head");
            return Process(t);
        }
    }

    private bool SAfterHead(JsoupToken t)
    {
        if (IsWhitespaceToken(t))
        {
            InsertCharacterNode(t);
        }
        else if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (t.IsDoctype)
        {
            // 忽略
        }
        else if (t.IsStartTag)
        {
            var name = t.Norm;
            if (string.Equals(name, "html", StringComparison.Ordinal))
            {
                return ProcessState(JsoupState.InBody, t);
            }

            if (string.Equals(name, "body", StringComparison.Ordinal))
            {
                InsertElementFor(t);
                framesetOk = false;
                Transition(JsoupState.InBody);
            }
            else if (string.Equals(name, "frameset", StringComparison.Ordinal))
            {
                InsertElementFor(t);
                Transition(JsoupState.InFrameset);
            }
            else if (InBodyStartToHead.Contains(name))
            {
                var head = headEl;
                if (head is not null)
                {
                    Push(head);
                }

                ProcessState(JsoupState.InHead, t);
                if (head is not null)
                {
                    RemoveFromStack(head);
                }
            }
            else if (string.Equals(name, "head", StringComparison.Ordinal))
            {
                return false;
            }
            else
            {
                AnythingElse();
            }
        }
        else if (t.IsEndTag)
        {
            var name = t.Norm;
            if (AfterHeadBody.Contains(name))
            {
                AnythingElse();
            }
            else if (string.Equals(name, "template", StringComparison.Ordinal))
            {
                ProcessState(JsoupState.InHead, t);
            }
            else
            {
                return false;
            }
        }
        else
        {
            AnythingElse();
        }

        return true;

        bool AnythingElse()
        {
            ProcessStartTag("body");
            framesetOk = true;
            return Process(t);
        }
    }

    private bool SInBody(JsoupToken t)
    {
        switch (t.Typ)
        {
            case JsoupTokType.Char:
                {
                    t.NormalizeNulls(false);
                    if (t.Data.IsEmpty)
                    {
                        break;
                    }

                    var disable = framesetOk && !IsWhitespaceToken(t);
                    ReconstructFormattingElements();
                    InsertCharacterNode(t);
                    if (disable)
                    {
                        framesetOk = false;
                    }

                    break;
                }

            case JsoupTokType.Comment:
                InsertCommentNode(t);
                break;
            case JsoupTokType.Doctype:
                return false;
            case JsoupTokType.Start:
                return InBodyStartTag(t);
            case JsoupTokType.End:
                return InBodyEndTag(t);
            case JsoupTokType.Eof:
                if (tmplModes.Count > 0)
                {
                    return ProcessState(JsoupState.InTemplate, t);
                }

                break;
        }

        return true;
    }

    private bool InBodyStartTag(JsoupToken t)
    {
        var name = t.Norm;
        switch (name)
        {
            case "a":
                {
                    if (GetActiveFormattingElement("a") is not null)
                    {
                        ProcessEndTag("a");
                        var remaining = GetFromStack("a");
                        if (remaining is not null)
                        {
                            RemoveFromActiveFormattingElements(remaining);
                            RemoveFromStack(remaining);
                        }
                    }

                    ReconstructFormattingElements();
                    var el = InsertElementFor(t);
                    PushActiveFormattingElements(el);
                    break;
                }

            case "span":
                ReconstructFormattingElements();
                InsertElementFor(t);
                break;
            case "li":
                framesetOk = false;
                for (var i = stack.Count - 1; i > 0; i--)
                {
                    var el = stack[i];
                    if (string.Equals(el.Norm, "li", StringComparison.Ordinal))
                    {
                        ProcessEndTag("li");
                        break;
                    }

                    if (IsSpecial(el) && !LiBreakers.Contains(el.Norm))
                    {
                        break;
                    }
                }

                if (InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                InsertElementFor(t);
                break;
            case "html":
                if (OnStack("template"))
                {
                    return false;
                }

                if (stack.Count > 0)
                {
                    MergeAttributes(t, stack[0]);
                }

                break;
            case "body":
                {
                    if (stack.Count < 2 || !stack[1].IsHtmlNamed("body") || OnStack("template"))
                    {
                        return false;
                    }

                    framesetOk = false;
                    var body = GetFromStack("body");
                    if (body is not null)
                    {
                        MergeAttributes(t, body);
                    }

                    break;
                }

            case "frameset":
                {
                    if (stack.Count < 2 || !stack[1].IsHtmlNamed("body"))
                    {
                        return false;
                    }

                    if (!framesetOk)
                    {
                        return false;
                    }

                    var second = stack[1];
                    if (second.Parent is not null)
                    {
                        second.Detach();
                    }

                    while (stack.Count > 1)
                    {
                        stack.RemoveAt(stack.Count - 1);
                    }

                    InsertElementFor(t);
                    Transition(JsoupState.InFrameset);
                    break;
                }

            case "form":
                if (formEl is not null && !IsParsingTemplateContents())
                {
                    return false;
                }

                if (InButtonScope("p"))
                {
                    CloseElement("p");
                }

                InsertFormElement(t, true);
                break;
            case "plaintext":
                if (InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                InsertElementFor(t);
                tk.Transition(JsoupTs.Plaintext);
                break;
            case "button":
                if (InButtonScope("button"))
                {
                    ProcessEndTag("button");
                    Process(t);
                }
                else
                {
                    ReconstructFormattingElements();
                    InsertElementFor(t);
                    framesetOk = false;
                }

                break;
            case "nobr":
                {
                    ReconstructFormattingElements();
                    if (InScope("nobr"))
                    {
                        ProcessEndTag("nobr");
                        ReconstructFormattingElements();
                    }

                    var el = InsertElementFor(t);
                    PushActiveFormattingElements(el);
                    break;
                }

            case "table":
                if (!Quirks && InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                InsertElementFor(t);
                framesetOk = false;
                Transition(JsoupState.InTable);
                break;
            case "input":
                {
                    if (FragmentContextIs("select"))
                    {
                        return false;
                    }

                    if (InScope("select"))
                    {
                        PopStackToClose("select");
                    }

                    ReconstructFormattingElements();
                    var el = InsertEmptyElementFor(t);
                    if (!JsoupText.EqualFold(el.AttrOf("type"), "hidden"))
                    {
                        framesetOk = false;
                    }

                    break;
                }

            case "hr":
                if (InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                if (InScope("select"))
                {
                    GenerateImpliedEndTags();
                }

                InsertEmptyElementFor(t);
                framesetOk = false;
                break;
            case "image":
                // Jsoup 用 getFromStack("svg") 只查 HTML 命名空间，SVG 里的 svg 查不到，所以总是改成 img
                return Process(t.SetName("img"));
            case "textarea":
                {
                    tk.IgnoreLeadingLf();
                    framesetOk = false;
                    var ok = TextState(name, JsoupNs.Html, out var st);
                    HandleTextState(t, st, ok);
                    break;
                }

            case "xmp":
                {
                    if (InButtonScope("p"))
                    {
                        ProcessEndTag("p");
                    }

                    ReconstructFormattingElements();
                    framesetOk = false;
                    var ok = TextState(name, JsoupNs.Html, out var st);
                    HandleTextState(t, st, ok);
                    break;
                }

            case "iframe":
                {
                    framesetOk = false;
                    var ok = TextState(name, JsoupNs.Html, out var st);
                    HandleTextState(t, st, ok);
                    break;
                }

            case "noembed":
                {
                    var ok = TextState(name, JsoupNs.Html, out var st);
                    HandleTextState(t, st, ok);
                    break;
                }

            case "noscript":
                ReconstructFormattingElements();
                StartNoscript(t);
                break;
            case "select":
                if (FragmentContextIs("select"))
                {
                    return false;
                }

                if (InScope("select"))
                {
                    PopStackToClose("select");
                    break;
                }

                ReconstructFormattingElements();
                InsertElementFor(t);
                framesetOk = false;
                break;
            case "math":
                ReconstructFormattingElements();
                InsertForeignElementFor(t, JsoupNs.Math);
                break;
            case "svg":
                ReconstructFormattingElements();
                InsertForeignElementFor(t, JsoupNs.Svg);
                break;
            case "h1":
            case "h2":
            case "h3":
            case "h4":
            case "h5":
            case "h6":
                if (InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                if (HasCurrentElement() && Headings.Contains(CurrentElement().Norm))
                {
                    Pop();
                }

                InsertElementFor(t);
                break;
            case "pre":
            case "listing":
                if (InButtonScope("p"))
                {
                    ProcessEndTag("p");
                }

                InsertElementFor(t);
                tk.IgnoreLeadingLf();
                framesetOk = false;
                break;
            case "dd":
            case "dt":
                {
                    framesetOk = false;
                    var bottom = stack.Count - 1;
                    var upper = bottom >= 24 ? bottom - 24 : 0;
                    for (var i = bottom; i >= upper; i--)
                    {
                        var el = stack[i];
                        if (DdDt.Contains(el.Norm))
                        {
                            ProcessEndTag(el.Norm);
                            break;
                        }

                        if (IsSpecial(el) && !LiBreakers.Contains(el.Norm))
                        {
                            break;
                        }
                    }

                    if (InButtonScope("p"))
                    {
                        ProcessEndTag("p");
                    }

                    InsertElementFor(t);
                    break;
                }

            case "option":
                if (InScope("select"))
                {
                    GenerateImpliedEndTagsExcept("optgroup");
                }
                else if (CurrentElementIs("option"))
                {
                    ProcessEndTag("option");
                }

                ReconstructFormattingElements();
                InsertElementFor(t);
                break;
            case "optgroup":
                if (InScope("select"))
                {
                    GenerateImpliedEndTags();
                }
                else if (CurrentElementIs("option"))
                {
                    ProcessEndTag("option");
                }

                ReconstructFormattingElements();
                InsertElementFor(t);
                break;
            case "rb":
            case "rtc":
                if (InScope("ruby"))
                {
                    GenerateImpliedEndTags();
                }

                InsertElementFor(t);
                break;
            case "rp":
            case "rt":
                if (InScope("ruby"))
                {
                    GenerateImpliedEndTagsExcept("rtc");
                }

                InsertElementFor(t);
                break;
            case "area":
            case "br":
            case "embed":
            case "img":
            case "keygen":
            case "wbr":
                ReconstructFormattingElements();
                InsertEmptyElementFor(t);
                framesetOk = false;
                break;
            case "b":
            case "big":
            case "code":
            case "em":
            case "font":
            case "i":
            case "s":
            case "small":
            case "strike":
            case "strong":
            case "tt":
            case "u":
                {
                    ReconstructFormattingElements();
                    var el = InsertElementFor(t);
                    PushActiveFormattingElements(el);
                    break;
                }

            default:
                {
                    if (InBodyStartToHead.Contains(name))
                    {
                        return ProcessState(JsoupState.InHead, t);
                    }

                    var hasText = TextState(name, JsoupNs.Html, out var st);
                    if (hasText)
                    {
                        HandleTextState(t, st, true);
                    }
                    else if (InBodyStartPClosers.Contains(name))
                    {
                        if (InButtonScope("p"))
                        {
                            ProcessEndTag("p");
                        }

                        InsertElementFor(t);
                    }
                    else if (Applets.Contains(name))
                    {
                        ReconstructFormattingElements();
                        InsertElementFor(t);
                        InsertMarkerToFormattingElements();
                        framesetOk = false;
                    }
                    else if (MediaTags.Contains(name))
                    {
                        InsertEmptyElementFor(t);
                    }
                    else if (InBodyStartDrop.Contains(name))
                    {
                        return false;
                    }
                    else
                    {
                        ReconstructFormattingElements();
                        InsertElementFor(t);
                    }

                    break;
                }
        }

        return true;
    }

    private bool InBodyEndTag(JsoupToken t)
    {
        var name = t.Norm;
        switch (name)
        {
            case "template":
                ProcessState(JsoupState.InHead, t);
                break;
            case "sarcasm":
            case "span":
                return AnyOtherEndTag(t);
            case "li":
                if (!InListItemScope(name))
                {
                    return false;
                }

                GenerateImpliedEndTagsExcept(name);
                PopStackToClose(name);
                break;
            case "body":
                if (!InScope("body"))
                {
                    return false;
                }

                Transition(JsoupState.AfterBody);
                break;
            case "html":
                if (!OnStack("body"))
                {
                    return false;
                }

                Transition(JsoupState.AfterBody);
                return Process(t);
            case "form":
                if (!IsParsingTemplateContents())
                {
                    var currentForm = formEl;
                    formEl = null;
                    if (currentForm is null || !InScope(name))
                    {
                        return false;
                    }

                    GenerateImpliedEndTags();
                    RemoveFromStack(currentForm);
                }
                else
                {
                    if (!InScope(name))
                    {
                        return false;
                    }

                    GenerateImpliedEndTags();
                    PopStackToClose(name);
                }

                break;
            case "p":
                if (!InButtonScope(name))
                {
                    ProcessStartTag(name);
                    return Process(t);
                }

                GenerateImpliedEndTagsExcept(name);
                PopStackToClose(name);
                break;
            case "dd":
            case "dt":
                if (!InScope(name))
                {
                    return false;
                }

                GenerateImpliedEndTagsExcept(name);
                PopStackToClose(name);
                break;
            case "h1":
            case "h2":
            case "h3":
            case "h4":
            case "h5":
            case "h6":
                if (!HasHeadingInScope())
                {
                    return false;
                }

                GenerateImpliedEndTagsExcept(name);
                PopStackToCloseSet(Headings);
                break;
            case "br":
                ProcessStartTag("br");
                return false;
            default:
                if (AdoptionFormatters.Contains(name))
                {
                    return InBodyEndTagAdoption(t);
                }

                if (InBodyEndClosers.Contains(name))
                {
                    if (!InScope(name))
                    {
                        return false;
                    }

                    GenerateImpliedEndTags();
                    PopStackToClose(name);
                }
                else if (Applets.Contains(name))
                {
                    // Jsoup 这里写的是 inScope("name")（字面量），照搬
                    if (!InScope("name"))
                    {
                        if (!InScope(name))
                        {
                            return false;
                        }

                        GenerateImpliedEndTags();
                        PopStackToClose(name);
                        ClearFormattingElementsToLastMarker();
                    }
                }
                else
                {
                    return AnyOtherEndTag(t);
                }

                break;
        }

        return true;
    }

    private bool AnyOtherEndTag(JsoupToken t)
    {
        var name = t.Norm;
        if (GetFromStack(name) is null)
        {
            return false;
        }

        for (var pos = stack.Count - 1; pos >= 0; pos--)
        {
            var node = stack[pos];
            if (string.Equals(node.Norm, name, StringComparison.Ordinal))
            {
                GenerateImpliedEndTagsExcept(name);
                PopStackToClose(name);
                break;
            }

            if (IsSpecial(node))
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>对应 adoption agency 算法（Jsoup 的实现，外层最多 8 轮）。</summary>
    private bool InBodyEndTagAdoption(JsoupToken t)
    {
        var subject = t.Norm;
        if (CurrentElementIs(subject) && !IsInActiveFormattingElements(CurrentElement()))
        {
            Pop();
            return true;
        }

        for (var outer = 0; outer < 8; outer++)
        {
            var formatEl = GetActiveFormattingElement(subject);
            if (formatEl is null)
            {
                return AnyOtherEndTag(t);
            }

            var formatPos = -1;
            for (var i = stack.Count - 1; i >= 0; i--)
            {
                if (ReferenceEquals(stack[i], formatEl))
                {
                    formatPos = i;
                    break;
                }
            }

            if (formatPos == -1)
            {
                RemoveFromActiveFormattingElements(formatEl);
                return true;
            }

            if (!InScopeEl(formatEl))
            {
                return false;
            }

            JsoupNode? furthest = null;
            var blockPos = formatPos + 1;
            for (; blockPos < stack.Count; blockPos++)
            {
                var el = stack[blockPos];
                if (IsSpecial(el))
                {
                    furthest = el;
                    break;
                }
            }

            if (furthest is null)
            {
                while (!ReferenceEquals(CurrentElement(), formatEl))
                {
                    Pop();
                }

                Pop();
                RemoveFromActiveFormattingElements(formatEl);
                return true;
            }

            if (formatPos == 0)
            {
                return true;
            }

            var commonAncestor = stack[formatPos - 1];
            var bookmark = formatEl;
            var lastNode = furthest;
            var inner = 0;
            for (var nodePos = blockPos - 1; ; nodePos--)
            {
                inner++;
                if (nodePos < 0 || nodePos >= stack.Count)
                {
                    return true;
                }

                var node = stack[nodePos];
                if (ReferenceEquals(node, formatEl))
                {
                    break;
                }

                if (inner > 3)
                {
                    RemoveFromActiveFormattingElements(node);
                }

                if (!IsInActiveFormattingElements(node))
                {
                    RemoveFromStack(node);
                    continue;
                }

                var replacementNode = RecreateElement(node);
                ReplaceActiveFormattingElement(node, replacementNode);
                stack[nodePos] = replacementNode;
                node = replacementNode;
                if (ReferenceEquals(lastNode, furthest))
                {
                    bookmark = node;
                }

                node.AppendChild(lastNode);
                lastNode = node;
            }

            InsertAdopted(lastNode, commonAncestor);
            var replacement = RecreateElement(formatEl);
            foreach (var c in furthest.Children.ToArray())
            {
                replacement.AppendChild(c);
            }

            furthest.AppendChild(replacement);
            ReplaceFormattingElement(formatEl, replacement, bookmark);
            RemoveFromStack(formatEl);
            InsertOnStackAfter(furthest, replacement);
        }

        return true;
    }

    private bool SText(JsoupToken t)
    {
        if (t.IsCharacter)
        {
            InsertCharacterNode(t);
        }
        else if (t.IsEof)
        {
            Pop();
            Transition(origState);
            if (state == JsoupState.Text)
            {
                Transition(JsoupState.InBody);
            }

            return Process(t);
        }
        else if (t.IsEndTag)
        {
            Pop();
            Transition(origState);
        }

        return true;
    }

    private bool SInTable(JsoupToken t)
    {
        if (t.IsCharacter && HasCurrentElement() && TableFoster.Contains(CurrentElement().Norm))
        {
            pending.Clear();
            MarkInsertionMode();
            Transition(JsoupState.InTableText);
            return Process(t);
        }

        if (t.IsComment)
        {
            InsertCommentNode(t);
            return true;
        }

        if (t.IsDoctype)
        {
            return false;
        }

        if (t.IsStartTag)
        {
            var name = t.Norm;
            if (string.Equals(name, "caption", StringComparison.Ordinal))
            {
                ClearStackToTableContext();
                InsertMarkerToFormattingElements();
                InsertElementFor(t);
                Transition(JsoupState.InCaption);
            }
            else if (string.Equals(name, "colgroup", StringComparison.Ordinal))
            {
                ClearStackToTableContext();
                InsertElementFor(t);
                Transition(JsoupState.InColumnGroup);
            }
            else if (string.Equals(name, "col", StringComparison.Ordinal))
            {
                ClearStackToTableContext();
                ProcessStartTag("colgroup");
                return Process(t);
            }
            else if (TableToBody.Contains(name))
            {
                ClearStackToTableContext();
                InsertElementFor(t);
                Transition(JsoupState.InTableBody);
            }
            else if (TableAddBody.Contains(name))
            {
                ClearStackToTableContext();
                ProcessStartTag("tbody");
                return Process(t);
            }
            else if (string.Equals(name, "table", StringComparison.Ordinal))
            {
                if (!InTableScope(name))
                {
                    return false;
                }

                PopStackToClose(name);
                if (!ResetInsertionMode())
                {
                    InsertElementFor(t);
                    return true;
                }

                return Process(t);
            }
            else if (TableToHead.Contains(name))
            {
                return ProcessState(JsoupState.InHead, t);
            }
            else if (string.Equals(name, "noscript", StringComparison.Ordinal))
            {
                StartNoscript(t);
            }
            else if (string.Equals(name, "input", StringComparison.Ordinal))
            {
                if (!(t.HasAttributes && JsoupText.EqualFold(AttrGet(t, "type"), "hidden")))
                {
                    return TableAnythingElse(t);
                }

                InsertEmptyElementFor(t);
            }
            else if (string.Equals(name, "form", StringComparison.Ordinal))
            {
                if (formEl is not null && !IsParsingTemplateContents())
                {
                    return false;
                }

                InsertFormElement(t, false);
            }
            else
            {
                return TableAnythingElse(t);
            }

            return true;
        }

        if (t.IsEndTag)
        {
            var name = t.Norm;
            if (string.Equals(name, "table", StringComparison.Ordinal))
            {
                if (!InTableScope(name))
                {
                    return false;
                }

                PopStackToClose("table");
                ResetInsertionMode();
            }
            else if (TableEndErr.Contains(name))
            {
                return false;
            }
            else if (string.Equals(name, "template", StringComparison.Ordinal))
            {
                ProcessState(JsoupState.InHead, t);
            }
            else
            {
                return TableAnythingElse(t);
            }

            return true;
        }

        if (t.IsEof)
        {
            return ProcessState(JsoupState.InBody, t);
        }

        return TableAnythingElse(t);
    }

    private bool TableAnythingElse(JsoupToken t)
    {
        ProcessWithFosterInserts(t);
        return true;
    }

    /// <summary>对应 Attributes.get(key)：区分大小写，null 值按空串。</summary>
    private static string AttrGet(JsoupToken t, string key)
    {
        foreach (var a in t.Attrs)
        {
            if (string.Equals(a.Key, key, StringComparison.Ordinal))
            {
                return a.Val;
            }
        }

        return "";
    }

    private bool SInTableText(JsoupToken t)
    {
        if (t.IsCharacter)
        {
            t.NormalizeNulls(false);
            if (!t.Data.IsEmpty)
            {
                var cp = new JsoupToken(JsoupTokType.Char) { HasNull = t.HasNull, IsCData = t.IsCData };
                cp.Data.Set(t.Data.Val());
                pending.Add(cp);
            }

            return true;
        }

        if (pending.Count > 0)
        {
            foreach (var c in pending)
            {
                if (!IsWhitespaceToken(c))
                {
                    ProcessWithFosterInserts(c);
                }
                else
                {
                    InsertCharacterNode(c);
                }
            }

            pending.Clear();
        }

        Transition(origState);
        return Process(t);
    }

    private bool SInCaption(JsoupToken t)
    {
        if (t.IsEndTag && string.Equals(t.Norm, "caption", StringComparison.Ordinal))
        {
            if (!InTableScope("caption"))
            {
                return false;
            }

            GenerateImpliedEndTags();
            PopStackToClose("caption");
            ClearFormattingElementsToLastMarker();
            Transition(JsoupState.InTable);
        }
        else if ((t.IsStartTag && CellCol.Contains(t.Norm)) || (t.IsEndTag && string.Equals(t.Norm, "table", StringComparison.Ordinal)))
        {
            if (!InTableScope("caption"))
            {
                return false;
            }

            GenerateImpliedEndTagsThorough(false);
            PopStackToClose("caption");
            ClearFormattingElementsToLastMarker();
            Transition(JsoupState.InTable);
            SInTable(t);
        }
        else if (t.IsEndTag && CaptionIgnore.Contains(t.Norm))
        {
            return false;
        }
        else
        {
            return ProcessState(JsoupState.InBody, t);
        }

        return true;
    }

    private bool SInColumnGroup(JsoupToken t)
    {
        if (IsWhitespaceToken(t))
        {
            InsertCharacterNode(t);
            return true;
        }

        switch (t.Typ)
        {
            case JsoupTokType.Comment:
                InsertCommentNode(t);
                break;
            case JsoupTokType.Doctype:
                break;
            case JsoupTokType.Start:
                switch (t.Norm)
                {
                    case "html":
                        return ProcessState(JsoupState.InBody, t);
                    case "col":
                        InsertEmptyElementFor(t);
                        break;
                    case "template":
                        ProcessState(JsoupState.InHead, t);
                        break;
                    default:
                        return ColumnGroupAnythingElse(t);
                }

                break;
            case JsoupTokType.End:
                switch (t.Norm)
                {
                    case "colgroup":
                        if (!CurrentElementIs("colgroup"))
                        {
                            return false;
                        }

                        Pop();
                        Transition(JsoupState.InTable);
                        break;
                    case "col":
                        return false;
                    case "template":
                        ProcessState(JsoupState.InHead, t);
                        break;
                    default:
                        return ColumnGroupAnythingElse(t);
                }

                break;
            case JsoupTokType.Eof:
                return ProcessState(JsoupState.InBody, t);
            default:
                return ColumnGroupAnythingElse(t);
        }

        return true;
    }

    private bool ColumnGroupAnythingElse(JsoupToken t)
    {
        if (!CurrentElementIs("colgroup"))
        {
            return false;
        }

        Pop();
        Transition(JsoupState.InTable);
        Process(t);
        return true;
    }

    private bool SInTableBody(JsoupToken t)
    {
        switch (t.Typ)
        {
            case JsoupTokType.Start:
                {
                    var name = t.Norm;
                    if (string.Equals(name, "tr", StringComparison.Ordinal))
                    {
                        ClearStackToTableBodyContext();
                        InsertElementFor(t);
                        Transition(JsoupState.InRow);
                    }
                    else if (CellNames.Contains(name))
                    {
                        ProcessStartTag("tr");
                        return Process(t);
                    }
                    else if (TableBodyExit.Contains(name))
                    {
                        return ExitTableBody(t);
                    }
                    else
                    {
                        return ProcessState(JsoupState.InTable, t);
                    }

                    break;
                }

            case JsoupTokType.End:
                {
                    var name = t.Norm;
                    if (TableEndIgnore.Contains(name))
                    {
                        if (!InTableScope(name))
                        {
                            return false;
                        }

                        ClearStackToTableBodyContext();
                        Pop();
                        Transition(JsoupState.InTable);
                    }
                    else if (string.Equals(name, "table", StringComparison.Ordinal))
                    {
                        return ExitTableBody(t);
                    }
                    else if (TableBodyEndIgnore.Contains(name))
                    {
                        return false;
                    }
                    else
                    {
                        return ProcessState(JsoupState.InTable, t);
                    }

                    break;
                }

            default:
                return ProcessState(JsoupState.InTable, t);
        }

        return true;
    }

    private bool ExitTableBody(JsoupToken t)
    {
        if (!(InTableScope("tbody") || InTableScope("thead") || InTableScope("tfoot")))
        {
            return false;
        }

        ClearStackToTableBodyContext();
        ProcessEndTag(CurrentElement().Norm);
        return Process(t);
    }

    private bool SInRow(JsoupToken t)
    {
        if (t.IsStartTag)
        {
            var name = t.Norm;
            if (CellNames.Contains(name))
            {
                ClearStackToTableRowContext();
                InsertElementFor(t);
                Transition(JsoupState.InCell);
                InsertMarkerToFormattingElements();
            }
            else if (RowMissing.Contains(name))
            {
                if (!InTableScope("tr"))
                {
                    return false;
                }

                ClearStackToTableRowContext();
                Pop();
                Transition(JsoupState.InTableBody);
                return Process(t);
            }
            else
            {
                return ProcessState(JsoupState.InTable, t);
            }
        }
        else if (t.IsEndTag)
        {
            var name = t.Norm;
            if (string.Equals(name, "tr", StringComparison.Ordinal))
            {
                if (!InTableScope(name))
                {
                    return false;
                }

                ClearStackToTableRowContext();
                Pop();
                Transition(JsoupState.InTableBody);
            }
            else if (string.Equals(name, "table", StringComparison.Ordinal))
            {
                if (!InTableScope("tr"))
                {
                    return false;
                }

                ClearStackToTableRowContext();
                Pop();
                Transition(JsoupState.InTableBody);
                return Process(t);
            }
            else if (TableToBody.Contains(name))
            {
                if (!InTableScope(name))
                {
                    return false;
                }

                if (!InTableScope("tr"))
                {
                    return false;
                }

                ClearStackToTableRowContext();
                Pop();
                Transition(JsoupState.InTableBody);
                return Process(t);
            }
            else if (RowIgnore.Contains(name))
            {
                return false;
            }
            else
            {
                return ProcessState(JsoupState.InTable, t);
            }
        }
        else
        {
            return ProcessState(JsoupState.InTable, t);
        }

        return true;
    }

    private bool SInCell(JsoupToken t)
    {
        if (t.IsEndTag)
        {
            var name = t.Norm;
            if (CellNames.Contains(name))
            {
                if (!InTableScope(name))
                {
                    Transition(JsoupState.InRow);
                    return false;
                }

                GenerateImpliedEndTags();
                PopStackToClose(name);
                ClearFormattingElementsToLastMarker();
                Transition(JsoupState.InRow);
            }
            else if (CellBody.Contains(name))
            {
                return false;
            }
            else if (CellTable.Contains(name))
            {
                if (!InTableScope(name))
                {
                    return false;
                }

                CloseCell();
                return Process(t);
            }
            else
            {
                return ProcessState(JsoupState.InBody, t);
            }
        }
        else if (t.IsStartTag && CellCol.Contains(t.Norm))
        {
            if (!(InTableScope("td") || InTableScope("th")))
            {
                return false;
            }

            CloseCell();
            return Process(t);
        }
        else
        {
            return ProcessState(JsoupState.InBody, t);
        }

        return true;
    }

    private void CloseCell()
    {
        if (InTableScope("td"))
        {
            ProcessEndTag("td");
        }
        else
        {
            ProcessEndTag("th");
        }
    }

    private bool SInTemplate(JsoupToken t)
    {
        switch (t.Typ)
        {
            case JsoupTokType.Char:
            case JsoupTokType.Comment:
            case JsoupTokType.Doctype:
                ProcessState(JsoupState.InBody, t);
                break;
            case JsoupTokType.Start:
                {
                    var name = t.Norm;
                    if (TemplateToHead.Contains(name))
                    {
                        ProcessState(JsoupState.InHead, t);
                    }
                    else if (TemplateToTable.Contains(name))
                    {
                        return SwitchTemplateMode(t, JsoupState.InTable);
                    }
                    else if (string.Equals(name, "col", StringComparison.Ordinal))
                    {
                        return SwitchTemplateMode(t, JsoupState.InColumnGroup);
                    }
                    else if (string.Equals(name, "tr", StringComparison.Ordinal))
                    {
                        return SwitchTemplateMode(t, JsoupState.InTableBody);
                    }
                    else if (name is "td" or "th")
                    {
                        return SwitchTemplateMode(t, JsoupState.InRow);
                    }
                    else
                    {
                        return SwitchTemplateMode(t, JsoupState.InBody);
                    }

                    break;
                }

            case JsoupTokType.End:
                if (!string.Equals(t.Norm, "template", StringComparison.Ordinal))
                {
                    return false;
                }

                ProcessState(JsoupState.InHead, t);
                break;
            case JsoupTokType.Eof:
                if (!OnStack("template"))
                {
                    return true;
                }

                while (OnStack("template"))
                {
                    PopStackToClose("template");
                    ClearFormattingElementsToLastMarker();
                    PopTemplateMode();
                    ResetInsertionMode();
                }

                return Process(t);
        }

        return true;
    }

    private bool SwitchTemplateMode(JsoupToken t, JsoupState mode)
    {
        PopTemplateMode();
        PushTemplateMode(mode);
        Transition(mode);
        return Process(t);
    }

    private bool SAfterBody(JsoupToken t)
    {
        var html = GetFromStack("html");
        if (IsWhitespaceToken(t))
        {
            // 超出规范：body 还在栈上，但空白要放到 html 节点里（即 </body> 之后）
            if (html is not null)
            {
                InsertCharacterToElement(t, html);
            }
            else
            {
                ProcessState(JsoupState.InBody, t);
            }
        }
        else if (t.IsComment)
        {
            if (html is not null)
            {
                InsertCommentNodeTo(t, html);
            }
            else
            {
                InsertCommentNode(t);
            }
        }
        else if (t.IsDoctype)
        {
            return false;
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            return ProcessState(JsoupState.InBody, t);
        }
        else if (t.IsEndTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            if (fragmentParsing)
            {
                return false;
            }

            Transition(JsoupState.AfterAfterBody);
        }
        else if (t.IsEof)
        {
            // 结束
        }
        else
        {
            ResetBody();
            return Process(t);
        }

        return true;
    }

    private void ProcessFramesetCharacters(JsoupToken t)
    {
        var data = t.CharData();
        if (JsoupText.IsBlank(data))
        {
            InsertCharacterNode(t);
            return;
        }

        var ws = new StringBuilder();
        foreach (var c in data)
        {
            if (JsoupText.IsWs(c))
            {
                ws.Append(c);
            }
        }

        if (ws.Length > 0)
        {
            t.Data.Set(ws.ToString());
            t.HasNull = false;
            InsertCharacterNode(t);
        }
    }

    private bool SInFrameset(JsoupToken t)
    {
        if (t.IsCharacter)
        {
            ProcessFramesetCharacters(t);
        }
        else if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (t.IsDoctype)
        {
            return false;
        }
        else if (t.IsStartTag)
        {
            switch (t.Norm)
            {
                case "html":
                    return ProcessState(JsoupState.InBody, t);
                case "frameset":
                    InsertElementFor(t);
                    break;
                case "frame":
                    InsertEmptyElementFor(t);
                    break;
                case "noframes":
                    return ProcessState(JsoupState.InHead, t);
                default:
                    return false;
            }
        }
        else if (t.IsEndTag && string.Equals(t.Norm, "frameset", StringComparison.Ordinal))
        {
            if (!CurrentElementIs("frameset"))
            {
                return false;
            }

            Pop();
            if (!fragmentParsing && !CurrentElementIs("frameset"))
            {
                Transition(JsoupState.AfterFrameset);
            }
        }
        else if (t.IsEof)
        {
            if (!CurrentElementIs("html"))
            {
                return true;
            }
        }
        else
        {
            return false;
        }

        return true;
    }

    private bool SAfterFrameset(JsoupToken t)
    {
        if (t.IsCharacter)
        {
            ProcessFramesetCharacters(t);
        }
        else if (t.IsComment)
        {
            InsertCommentNode(t);
        }
        else if (t.IsDoctype)
        {
            return false;
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            return ProcessState(JsoupState.InBody, t);
        }
        else if (t.IsEndTag && string.Equals(t.Norm, "html", StringComparison.Ordinal))
        {
            Transition(JsoupState.AfterAfterFrameset);
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "noframes", StringComparison.Ordinal))
        {
            return ProcessState(JsoupState.InHead, t);
        }
        else if (t.IsEof)
        {
            // 结束
        }
        else
        {
            return false;
        }

        return true;
    }

    private bool SAfterAfterBody(JsoupToken t)
    {
        if (t.IsComment)
        {
            InsertCommentNodeTo(t, Doc);
        }
        else if (t.IsDoctype || (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal)))
        {
            return ProcessState(JsoupState.InBody, t);
        }
        else if (IsWhitespaceToken(t))
        {
            // 超出规范：body 和 html 还在栈上，但空白放到 </html> 之后（文档层）
            InsertCharacterToElement(t, Doc);
        }
        else if (t.IsEof)
        {
            // 结束
        }
        else
        {
            ResetBody();
            return Process(t);
        }

        return true;
    }

    private bool SAfterAfterFrameset(JsoupToken t)
    {
        if (t.IsComment)
        {
            InsertCommentNodeTo(t, Doc);
        }
        else if (t.IsDoctype || IsWhitespaceToken(t) || (t.IsStartTag && string.Equals(t.Norm, "html", StringComparison.Ordinal)))
        {
            return ProcessState(JsoupState.InBody, t);
        }
        else if (t.IsEof)
        {
            // 结束
        }
        else if (t.IsStartTag && string.Equals(t.Norm, "noframes", StringComparison.Ordinal))
        {
            return ProcessState(JsoupState.InHead, t);
        }
        else
        {
            return false;
        }

        return true;
    }

    private bool SForeign(JsoupToken t)
    {
        switch (t.Typ)
        {
            case JsoupTokType.Char:
                {
                    var disable = framesetOk && !JsoupText.IsBlank(t.CharData().Replace("\0", "", StringComparison.Ordinal));
                    InsertCharacterNodeR(t, true);
                    if (disable)
                    {
                        framesetOk = false;
                    }

                    break;
                }

            case JsoupTokType.Comment:
                InsertCommentNode(t);
                break;
            case JsoupTokType.Doctype:
                break;
            case JsoupTokType.Start:
                {
                    if (ForeignToHtml.Contains(t.Norm))
                    {
                        return BreakoutToHtml(t);
                    }

                    if (string.Equals(t.Norm, "font", StringComparison.Ordinal) && (HasAttrIgnoreCase(t, "color") || HasAttrIgnoreCase(t, "face") || HasAttrIgnoreCase(t, "size")))
                    {
                        return BreakoutToHtml(t);
                    }

                    var ns = CurrentElNs();
                    InsertForeignElementFor(t, ns);
                    if (string.Equals(ns, JsoupNs.Svg, StringComparison.Ordinal) && string.Equals(t.Norm, "script", StringComparison.Ordinal))
                    {
                        tk.Transition(JsoupTs.ScriptData);
                    }

                    break;
                }

            case JsoupTokType.End:
                {
                    if (t.Norm is "br" or "p")
                    {
                        return BreakoutToHtml(t);
                    }

                    if (string.Equals(t.Norm, "script", StringComparison.Ordinal) && CurrentElementIsNs("script", JsoupNs.Svg))
                    {
                        Pop();
                        return true;
                    }

                    var i = stack.Count - 1;
                    var el = stack[i];
                    while (i != 0)
                    {
                        if (string.Equals(el.Norm, t.Norm, StringComparison.Ordinal))
                        {
                            PopStackToCloseAnyNamespace(el.Norm);
                            return true;
                        }

                        i--;
                        el = stack[i];
                        if (el.IsHtml())
                        {
                            return ProcessState(state, t);
                        }
                    }

                    break;
                }
        }

        return true;
    }

    private static bool HasAttrIgnoreCase(JsoupToken t, string key)
    {
        foreach (var a in t.Attrs)
        {
            if (JsoupText.EqualFold(a.Key, key))
            {
                return true;
            }
        }

        return false;
    }

    private bool BreakoutToHtml(JsoupToken t)
    {
        while (stack.Count > 0)
        {
            var cur = CurrentElement();
            if (cur.IsHtml() || IsMathmlTextIntegration(cur) || IsHtmlIntegration(cur))
            {
                break;
            }

            Pop();
        }

        return ProcessState(state, t);
    }
}
