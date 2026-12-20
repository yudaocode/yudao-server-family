using System.Text;

namespace Yudao.Module.System.Mail;

// 移植自 Jsoup 1.24.1（MIT，Copyright (c) 2009-2026 Jonathan Hedley），经 Go 版（go/internal/system/mail/jsoup.go）翻译，许可见同目录 NOTICE。
// Token、CharacterReader 与 Tokeniser（含 TokeniserState 的各状态）。

internal enum JsoupTokType : byte
{
    Doctype,
    Start,
    End,
    Comment,
    Char,
    Eof,
}

/// <summary>对应 TokenData：Has 区分「没有数据」与「空串」。</summary>
internal sealed class JsoupBuf
{
    private readonly StringBuilder sb = new();

    internal bool Has { get; private set; }

    internal bool IsEmpty => sb.Length == 0;

    internal void Reset()
    {
        Has = false;
        sb.Clear();
    }

    internal void Set(string s)
    {
        Has = true;
        sb.Clear().Append(s);
    }

    internal void Append(string s)
    {
        Has = true;
        sb.Append(s);
    }

    internal void AppendCp(int cp)
    {
        Has = true;
        JsoupText.AppendCodePoint(sb, cp);
    }

    internal string Val() => sb.ToString();
}

internal sealed class JsoupToken(JsoupTokType typ)
{
    internal JsoupTokType Typ { get; } = typ;

    // 标签：Name 为标签名（保留输入大小写），Norm 为小写名
    internal JsoupBuf Name { get; } = new();

    internal string Norm { get; private set; } = "";

    internal bool SelfClosing { get; set; }

    internal List<JsoupAttr> Attrs { get; } = [];

    internal bool AttrList { get; private set; } // 对应 Java attributes != null

    internal JsoupBuf AttrName { get; } = new();

    internal JsoupBuf AttrValue { get; } = new();

    internal bool EmptyAttrV { get; set; }

    // 字符、注释（含处理指令）
    internal JsoupBuf Data { get; } = new();

    internal bool HasNull { get; set; }

    internal bool IsCData { get; set; }

    internal bool Bogus { get; set; }

    internal bool IsPi { get; set; }

    internal JsoupBuf Target { get; } = new();

    // doctype
    internal JsoupBuf DtName { get; } = new();

    internal string PubSys { get; set; } = "";

    internal JsoupBuf PubId { get; } = new();

    internal JsoupBuf SysId { get; } = new();

    internal bool ForceQuirks { get; set; }

    internal bool IsStartTag => Typ == JsoupTokType.Start;

    internal bool IsEndTag => Typ == JsoupTokType.End;

    internal bool IsCharacter => Typ == JsoupTokType.Char;

    internal bool IsComment => Typ == JsoupTokType.Comment;

    internal bool IsDoctype => Typ == JsoupTokType.Doctype;

    internal bool IsEof => Typ == JsoupTokType.Eof;

    internal bool HasAttributes => AttrList;

    internal string CharData() => Data.Val();

    internal static JsoupToken StartToken(string name) => new JsoupToken(JsoupTokType.Start).SetName(name);

    internal static JsoupToken EndToken(string name) => new JsoupToken(JsoupTokType.End).SetName(name);

    internal JsoupToken SetName(string name)
    {
        Name.Set(name);
        Norm = JsoupText.Lower(name);
        return this;
    }

    internal void AppendTagName(string s)
    {
        Name.Append(s.Replace('\0', '\uFFFD'));
        Norm = JsoupText.Lower(Name.Val());
    }

    private void ResetPendingAttr()
    {
        AttrName.Reset();
        AttrValue.Reset();
        EmptyAttrV = false;
    }

    /// <summary>对应 Token.Tag#newAttribute：结算上一个待定属性（总数不超过 512，同名属性由建元素时去重）。</summary>
    internal void NewAttribute()
    {
        AttrList = true;
        if (AttrName.Has && Attrs.Count < JsoupTreeBuilder.MaxAttributes)
        {
            var name = AttrName.Val();
            if (name.Length > 0)
            {
                if (AttrValue.Has)
                {
                    Attrs.Add(new JsoupAttr(name, AttrValue.Val(), true));
                }
                else
                {
                    Attrs.Add(new JsoupAttr(name, "", EmptyAttrV));
                }
            }
        }

        ResetPendingAttr();
    }

    internal void FinaliseTag()
    {
        if (AttrName.Has)
        {
            NewAttribute();
        }
    }

    internal void NormalizeNulls(bool replace)
    {
        if (!HasNull)
        {
            return;
        }

        var s = Data.Val();
        s = replace ? s.Replace('\0', '\uFFFD') : s.Replace("\0", "", StringComparison.Ordinal);
        Data.Set(s);
        HasNull = false;
    }

    internal void ResetChar()
    {
        Data.Reset();
        HasNull = false;
        IsCData = false;
    }
}

internal enum JsoupTs : byte
{
    Data,
    DataWhitespace,
    CharRefInData,
    Rcdata,
    CharRefInRcdata,
    Rawtext,
    ScriptData,
    Plaintext,
    TagOpen,
    EndTagOpen,
    TagName,
    RcdataLt,
    RcdataEndTagOpen,
    RcdataEndTagName,
    RawtextLt,
    RawtextEndTagOpen,
    RawtextEndTagName,
    ScriptLt,
    ScriptEndTagOpen,
    ScriptEndTagName,
    ScriptEscapeStart,
    ScriptEscapeStartDash,
    ScriptEscaped,
    ScriptEscapedDash,
    ScriptEscapedDashDash,
    ScriptEscapedLt,
    ScriptEscapedEndTagOpen,
    ScriptEscapedEndTagName,
    ScriptDoubleEscapeStart,
    ScriptDoubleEscaped,
    ScriptDoubleEscapedDash,
    ScriptDoubleEscapedDashDash,
    ScriptDoubleEscapedLt,
    ScriptDoubleEscapeEnd,
    BeforeAttrName,
    AttrName,
    AfterAttrName,
    BeforeAttrValue,
    AttrValueDouble,
    AttrValueSingle,
    AttrValueUnquoted,
    AfterAttrValueQuoted,
    SelfClosing,
    BogusComment,
    MarkupDeclOpen,
    PiOpen,
    PiTarget,
    AfterPiTarget,
    PiData,
    PiQuestionable,
    CommentStart,
    CommentStartDash,
    Comment,
    CommentEndDash,
    CommentEnd,
    CommentEndBang,
    Doctype,
    BeforeDoctypeName,
    DoctypeName,
    AfterDoctypeName,
    AfterDoctypePublicKeyword,
    BeforeDoctypePublicId,
    DoctypePublicIdDouble,
    DoctypePublicIdSingle,
    AfterDoctypePublicId,
    BetweenPubAndSys,
    AfterDoctypeSystemKeyword,
    BeforeDoctypeSystemId,
    DoctypeSystemIdDouble,
    DoctypeSystemIdSingle,
    AfterDoctypeSystemId,
    BogusDoctype,
    CdataSection,
}

internal sealed class JsoupTokenizer
{
    // CharacterReader.EOF：输入里真有 U+FFFF 时同样被当作 EOF
    internal const int Eof = 0xFFFF;
    private const int Nul = 0;
    private const int Repl = 0xFFFD;

    // 对应 Tokeniser.win1252Extensions（0x80 起 32 项）
    private static readonly int[] Win1252 =
    [
        0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
        0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
        0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
        0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178,
    ];

    private readonly int[] input;
    private readonly JsoupTreeBuilder tb;
    private readonly JsoupBuf dataBuffer = new();
    private int pos;

    private JsoupToken? emitPending;
    private JsoupToken tagPending = new(JsoupTokType.Start);
    private JsoupToken commentPending = new(JsoupTokType.Comment);
    private JsoupToken doctypePending = new(JsoupTokType.Doctype);
    private JsoupToken piPending = new(JsoupTokType.Comment);
    private string? lastStartTag;

    internal JsoupTokenizer(string text, JsoupTreeBuilder tb)
    {
        this.tb = tb;
        input = ToCodePoints(text);
        CharPending = new JsoupToken(JsoupTokType.Char);
    }

    internal JsoupToken CharPending { get; }

    internal JsoupTs State { get; private set; }

    /// <summary>UTF-16 转码点；成对的代理项合成一个码点，孤立的代理项保持原值。</summary>
    private static int[] ToCodePoints(string s)
    {
        var res = new int[s.Length];
        var n = 0;
        for (var i = 0; i < s.Length; i++)
        {
            var c = s[i];
            if (char.IsHighSurrogate(c) && i + 1 < s.Length && char.IsLowSurrogate(s[i + 1]))
            {
                res[n++] = char.ConvertToUtf32(c, s[i + 1]);
                i++;
            }
            else
            {
                res[n++] = c;
            }
        }

        return n == res.Length ? res : res[..n];
    }

    // ----- CharacterReader -----
    private bool IsEmpty() => pos >= input.Length;

    private int Cur() => pos >= input.Length || pos < 0 ? Eof : input[pos];

    private int Consume()
    {
        var c = Cur();
        pos++;
        return c;
    }

    private void Unconsume() => pos--;

    private void Advance() => pos++;

    private bool Matches(int c) => !IsEmpty() && input[pos] == c;

    private bool MatchesAny(params ReadOnlySpan<int> cs)
    {
        if (IsEmpty())
        {
            return false;
        }

        var c = input[pos];
        foreach (var x in cs)
        {
            if (x == c)
            {
                return true;
            }
        }

        return false;
    }

    private static bool IsAlpha(int c) => c is (>= 'a' and <= 'z') or (>= 'A' and <= 'Z');

    private static bool IsDigit(int c) => c is >= '0' and <= '9';

    private static bool IsHex(int c) => IsDigit(c) || c is (>= 'a' and <= 'f') or (>= 'A' and <= 'F');

    private bool MatchesAsciiAlpha() => !IsEmpty() && IsAlpha(input[pos]);

    private bool MatchesDigit() => !IsEmpty() && IsDigit(input[pos]);

    private bool MatchesSeq(string seq, bool fold)
    {
        var i = pos;
        foreach (int c0 in seq)
        {
            var c = c0;
            if (i >= input.Length)
            {
                return false;
            }

            var x = input[i];
            if (x != c)
            {
                if (!fold)
                {
                    return false;
                }

                if (x is >= 'A' and <= 'Z')
                {
                    x += 'a' - 'A';
                }

                if (c is >= 'A' and <= 'Z')
                {
                    c += 'a' - 'A';
                }

                if (x != c)
                {
                    return false;
                }
            }

            i++;
        }

        return true;
    }

    private bool MatchConsume(string seq)
    {
        if (MatchesSeq(seq, false))
        {
            pos += seq.Length;
            return true;
        }

        return false;
    }

    private bool MatchConsumeIgnoreCase(string seq)
    {
        if (MatchesSeq(seq, true))
        {
            pos += seq.Length;
            return true;
        }

        return false;
    }

    private string Take(int start, int p)
    {
        pos = p;
        if (p <= start)
        {
            return "";
        }

        var sb = new StringBuilder(p - start);
        for (var i = start; i < p; i++)
        {
            JsoupText.AppendCodePoint(sb, input[i]);
        }

        return sb.ToString();
    }

    /// <summary>读取满足条件的连续字符。</summary>
    private string ConsumeWhile(Func<int, bool> f)
    {
        var start = pos;
        var p = start;
        while (p < input.Length && f(input[p]))
        {
            p++;
        }

        return Take(start, p);
    }

    private string ConsumeToAny(params ReadOnlySpan<int> cs)
    {
        var start = pos;
        var p = start;
        while (p < input.Length)
        {
            var c = input[p];
            var stop = false;
            foreach (var x in cs)
            {
                if (x == c)
                {
                    stop = true;
                    break;
                }
            }

            if (stop)
            {
                break;
            }

            p++;
        }

        return Take(start, p);
    }

    private string ConsumeData() => ConsumeToAny('&', '<', Nul);

    private string ConsumeTagName()
    {
        return ConsumeWhile(static c => c is not ('\t' or '\n' or '\r' or '\f' or ' ' or '/' or '>'));
    }

    private string ConsumeLetterSequence() => ConsumeWhile(IsAlpha);

    private string ConsumeLetterThenDigitSequence()
    {
        var start = pos;
        var p = start;
        while (p < input.Length && IsAlpha(input[p]))
        {
            p++;
        }

        while (p < input.Length && IsDigit(input[p]))
        {
            p++;
        }

        return Take(start, p);
    }

    // ----- Tokeniser 本体 -----
    internal void Transition(JsoupTs s) => State = s;

    private void AdvanceTransition(JsoupTs s)
    {
        State = s;
        pos++;
    }

    /// <summary>对应 Tokeniser#read：返回下一个令牌；排队的标记要等已缓冲的文本先返回。</summary>
    internal JsoupToken Read()
    {
        while (emitPending is null)
        {
            Step();
        }

        var token = emitPending;
        if (!ReferenceEquals(token, CharPending) && CharPending.Data.Has)
        {
            return CharPending;
        }

        emitPending = null;
        return token;
    }

    /// <summary>对应 Tokeniser#readWhitespace：先把前导空白单独作为一个字符令牌。</summary>
    internal JsoupToken ReadWhitespace()
    {
        if (State == JsoupTs.Data && emitPending is null)
        {
            Transition(JsoupTs.DataWhitespace);
        }

        return Read();
    }

    private void EmitCharacters() => emitPending = CharPending;

    private void EmitToken(JsoupToken tok)
    {
        emitPending = tok;
        if (tok.Typ == JsoupTokType.Start)
        {
            lastStartTag = tok.Norm;
        }
    }

    private void EmitStr(string s)
    {
        if (s.Length == 0)
        {
            return;
        }

        CharPending.Data.Append(s);
    }

    private void EmitRune(int c)
    {
        CharPending.Data.AppendCp(c);
        if (c == Nul)
        {
            CharPending.HasNull = true;
        }
    }

    private void EmitCps(int[] cps)
    {
        if (cps[0] == 0)
        {
            CharPending.HasNull = true;
        }

        foreach (var cp in cps)
        {
            CharPending.Data.AppendCp(cp);
        }
    }

    private void EmitTagPending()
    {
        tagPending.FinaliseTag();
        EmitToken(tagPending);
    }

    private void CreateTagPending(bool start)
    {
        tagPending = new JsoupToken(start ? JsoupTokType.Start : JsoupTokType.End);
    }

    private void CreateCommentPending() => commentPending = new JsoupToken(JsoupTokType.Comment);

    private void CreateBogusCommentPending() => commentPending = new JsoupToken(JsoupTokType.Comment) { Bogus = true };

    private void EmitCommentPending() => EmitToken(commentPending);

    private void CreateDoctypePending() => doctypePending = new JsoupToken(JsoupTokType.Doctype);

    private void EmitDoctypePending() => EmitToken(doctypePending);

    private void CreatePiPending() => piPending = new JsoupToken(JsoupTokType.Comment) { IsPi = true };

    private void EmitPiPending() => EmitToken(piPending);

    private void EmitEof() => EmitToken(new JsoupToken(JsoupTokType.Eof));

    private void CreateTempBuffer() => dataBuffer.Reset();

    private bool IsCdataAllowed()
    {
        return tb.HasCurrentElement() && !string.Equals(tb.CurrentElNs(), JsoupNs.Html, StringComparison.Ordinal);
    }

    private bool IsAppropriateEndTagToken()
    {
        return lastStartTag is not null && string.Equals(tagPending.Norm, lastStartTag, StringComparison.Ordinal);
    }

    private bool IsAppropriateEndTagPrefix(int next)
    {
        if (lastStartTag is null)
        {
            return false;
        }

        var cand = tagPending.Norm;
        var n = cand.Length;
        if (next is >= 'A' and <= 'Z')
        {
            next += 'a' - 'A';
        }

        return n < lastStartTag.Length && lastStartTag.StartsWith(cand, StringComparison.Ordinal) && lastStartTag[n] == next;
    }

    /// <summary>对应 Tokeniser#ignoreLeadingLf：吞掉 pre、listing、textarea 开始标签后的第一个换行（含解码为 LF 的引用）。</summary>
    internal void IgnoreLeadingLf()
    {
        if (Matches('\r') || Matches('\n'))
        {
            if (Consume() == '\r')
            {
                MatchConsume("\n");
            }
        }
        else if (Matches('&'))
        {
            var cps = PeekCharRef();
            if (cps is not [10])
            {
                return;
            }

            Advance();
            CharRef(0, false);
        }
    }

    /// <summary>在当前 '&amp;' 处试探字符引用，不移动位置。</summary>
    private int[]? PeekCharRef()
    {
        var saved = pos;
        pos++;
        var cps = CharRef(0, false);
        pos = saved;
        return cps;
    }

    private bool IsWhitespaceReference()
    {
        var cps = PeekCharRef();
        if (cps is null)
        {
            return false;
        }

        foreach (var cp in cps)
        {
            if (!JsoupText.IsWs(cp))
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>
    /// 对应 Tokeniser#consumeCharacterReference：调用时 '&amp;' 已经消费；
    /// 成功返回解码出的 1 或 2 个码点，失败返回 null 并回到 '&amp;' 之后。
    /// </summary>
    private int[]? CharRef(int additional, bool inAttribute)
    {
        if (IsEmpty())
        {
            return null;
        }

        if (additional != 0 && additional == Cur())
        {
            return null;
        }

        if (MatchesAny('\t', '\n', '\r', '\f', ' ', '<', '&'))
        {
            return null;
        }

        var mark = pos;
        if (MatchConsume("#"))
        {
            var hex = MatchConsumeIgnoreCase("X");
            string numRef;
            int numBase;
            if (hex)
            {
                numRef = ConsumeWhile(IsHex);
                numBase = 16;
            }
            else
            {
                numRef = ConsumeWhile(IsDigit);
                numBase = 10;
            }

            if (numRef.Length == 0)
            {
                pos = mark;
                return null;
            }

            MatchConsume(";");
            var ok = TryParseInt(numRef, numBase, out var val);
            if (!ok || val > 0x10FFFF || val == 0)
            {
                return [Repl];
            }

            if (val >= 0x80 && val < 0x80 + Win1252.Length)
            {
                val = Win1252[val - 0x80];
            }

            return [val];
        }

        var nameRef = ConsumeLetterThenDigitSequence();
        var looksLegit = Matches(';');
        var found = JsoupEntities.IsBase(nameRef);
        var cps = "";
        if (!found && looksLegit && JsoupEntities.TryGet(nameRef, out var s))
        {
            found = true;
            cps = s;
        }

        if (!found)
        {
            pos = mark;
            if (inAttribute)
            {
                return null;
            }

            var prefix = JsoupEntities.FindBasePrefix(nameRef);
            if (prefix.Length == 0)
            {
                return null;
            }

            MatchConsume(prefix);
            nameRef = prefix;
        }

        if (inAttribute && (MatchesAsciiAlpha() || MatchesDigit() || Matches('=')))
        {
            pos = mark;
            return null;
        }

        MatchConsume(";");
        if (cps.Length == 0)
        {
            JsoupEntities.TryGet(nameRef, out var again);
            cps = again;
        }

        var res = new List<int>(2);
        for (var i = 0; i < cps.Length; i++)
        {
            if (char.IsHighSurrogate(cps[i]) && i + 1 < cps.Length && char.IsLowSurrogate(cps[i + 1]))
            {
                res.Add(char.ConvertToUtf32(cps[i], cps[i + 1]));
                i++;
            }
            else
            {
                res.Add(cps[i]);
            }
        }

        return [.. res];
    }

    /// <summary>对应 Integer.valueOf(s, base)：溢出视为无效。</summary>
    private static bool TryParseInt(string s, int numBase, out int value)
    {
        long v = 0;
        foreach (var c in s)
        {
            int d;
            if (c is >= '0' and <= '9')
            {
                d = c - '0';
            }
            else if (c is >= 'a' and <= 'f')
            {
                d = c - 'a' + 10;
            }
            else
            {
                d = c - 'A' + 10;
            }

            v = (v * numBase) + d;
            if (v > 0x7FFFFFFF)
            {
                value = 0;
                return false;
            }
        }

        value = (int)v;
        return true;
    }

    private void ReadCharRef(JsoupTs next)
    {
        var c = CharRef(0, false);
        if (c is null)
        {
            EmitRune('&');
        }
        else
        {
            EmitCps(c);
        }

        Transition(next);
    }

    private void ReadRawData(JsoupTs adv)
    {
        switch (Cur())
        {
            case '<':
                AdvanceTransition(adv);
                break;
            case Nul:
                Advance();
                EmitRune(Repl);
                break;
            case Eof:
                EmitEof();
                break;
            default:
                EmitStr(ConsumeToAny('<', Nul));
                break;
        }
    }

    private void ReadEndTag(JsoupTs endTagNameState, JsoupTs textState)
    {
        if (MatchesAsciiAlpha())
        {
            CreateTagPending(false);
            Transition(endTagNameState);
        }
        else
        {
            EmitStr("</");
            Transition(textState);
        }
    }

    private static bool IsCustomEndTagNameChar(int c) => c != '<' && c != '/' && c != '>' && !JsoupText.IsWs(c);

    private void HandleDataEndTag(JsoupTs elseTransition)
    {
        if (MatchesAsciiAlpha())
        {
            tagPending.AppendTagName(ConsumeLetterSequence());
            return;
        }

        if (!IsEmpty())
        {
            var c = Cur();
            if (IsCustomEndTagNameChar(c) && IsAppropriateEndTagPrefix(c))
            {
                Advance();
                tagPending.AppendTagName(JsoupText.CodePointString(c));
                return;
            }
        }

        if (IsAppropriateEndTagToken() && !IsEmpty())
        {
            switch (Cur())
            {
                case '\t':
                case '\n':
                case '\r':
                case '\f':
                case ' ':
                    Advance();
                    Transition(JsoupTs.BeforeAttrName);
                    return;
                case '/':
                    Advance();
                    Transition(JsoupTs.SelfClosing);
                    return;
                case '>':
                    Advance();
                    EmitTagPending();
                    Transition(JsoupTs.Data);
                    return;
            }
        }

        EmitStr("</");
        EmitStr(tagPending.Name.Val());
        Transition(elseTransition);
    }

    private void HandleDataDoubleEscapeTag(JsoupTs primary, JsoupTs fallback)
    {
        if (MatchesAsciiAlpha())
        {
            var name = ConsumeLetterSequence();
            dataBuffer.Append(JsoupText.Lower(name));
            EmitStr(name);
            return;
        }

        var c = Consume();
        switch (c)
        {
            case '\t':
            case '\n':
            case '\r':
            case '\f':
            case ' ':
            case '/':
            case '>':
                Transition(string.Equals(dataBuffer.Val(), "script", StringComparison.Ordinal) ? primary : fallback);
                EmitRune(c);
                break;
            default:
                Unconsume();
                Transition(fallback);
                break;
        }
    }

    private static bool IsHtmlPiTargetChar(int c)
    {
        return c is (>= 'A' and <= 'Z') or (>= 'a' and <= 'z') or (>= '0' and <= '9') or '-' or '_';
    }

    /// <summary>执行当前状态的一次读取，对应 TokeniserState#read。</summary>
    private void Step()
    {
        switch (State)
        {
            case JsoupTs.Data:
                switch (Cur())
                {
                    case '&':
                        AdvanceTransition(JsoupTs.CharRefInData);
                        break;
                    case '<':
                        AdvanceTransition(JsoupTs.TagOpen);
                        break;
                    case Nul:
                        EmitRune(Consume());
                        break;
                    case Eof:
                        EmitEof();
                        break;
                    default:
                        EmitStr(ConsumeData());
                        break;
                }

                break;
            case JsoupTs.DataWhitespace:
                {
                    var c = Cur();
                    if (JsoupText.IsWs(c))
                    {
                        EmitStr(ConsumeWhile(static x => JsoupText.IsWs(x)));
                    }
                    else if (c == '&' && IsWhitespaceReference())
                    {
                        Advance();
                        EmitCps(CharRef(0, false)!);
                    }
                    else
                    {
                        Transition(JsoupTs.Data);
                        if (c != Nul && CharPending.Data.Has)
                        {
                            EmitCharacters();
                        }
                    }

                    break;
                }

            case JsoupTs.CharRefInData:
                ReadCharRef(JsoupTs.Data);
                break;
            case JsoupTs.Rcdata:
                switch (Cur())
                {
                    case '&':
                        AdvanceTransition(JsoupTs.CharRefInRcdata);
                        break;
                    case '<':
                        AdvanceTransition(JsoupTs.RcdataLt);
                        break;
                    case Nul:
                        Advance();
                        EmitRune(Repl);
                        break;
                    case Eof:
                        EmitEof();
                        break;
                    default:
                        EmitStr(ConsumeData());
                        break;
                }

                break;
            case JsoupTs.CharRefInRcdata:
                ReadCharRef(JsoupTs.Rcdata);
                break;
            case JsoupTs.Rawtext:
                ReadRawData(JsoupTs.RawtextLt);
                break;
            case JsoupTs.ScriptData:
                ReadRawData(JsoupTs.ScriptLt);
                break;
            case JsoupTs.Plaintext:
                switch (Cur())
                {
                    case Nul:
                        Advance();
                        EmitRune(Repl);
                        break;
                    case Eof:
                        EmitEof();
                        break;
                    default:
                        EmitStr(ConsumeToAny(Nul));
                        break;
                }

                break;
            case JsoupTs.TagOpen:
                switch (Cur())
                {
                    case '!':
                        AdvanceTransition(JsoupTs.MarkupDeclOpen);
                        break;
                    case '/':
                        AdvanceTransition(JsoupTs.EndTagOpen);
                        break;
                    case '?':
                        AdvanceTransition(JsoupTs.PiOpen);
                        break;
                    default:
                        if (MatchesAsciiAlpha())
                        {
                            CreateTagPending(true);
                            Transition(JsoupTs.TagName);
                        }
                        else
                        {
                            EmitRune('<');
                            Transition(JsoupTs.Data);
                        }

                        break;
                }

                break;
            case JsoupTs.EndTagOpen:
                if (IsEmpty())
                {
                    EmitStr("</");
                    Transition(JsoupTs.Data);
                }
                else if (MatchesAsciiAlpha())
                {
                    CreateTagPending(false);
                    Transition(JsoupTs.TagName);
                }
                else if (Matches('>'))
                {
                    AdvanceTransition(JsoupTs.Data);
                }
                else
                {
                    CreateBogusCommentPending();
                    Transition(JsoupTs.BogusComment);
                }

                break;
            case JsoupTs.TagName:
                {
                    tagPending.AppendTagName(ConsumeTagName());
                    var c = Consume();
                    switch (c)
                    {
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            Transition(JsoupTs.BeforeAttrName);
                            break;
                        case '/':
                            Transition(JsoupTs.SelfClosing);
                            break;
                        case '>':
                            EmitTagPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            tagPending.AppendTagName("\uFFFD");
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            tagPending.AppendTagName(JsoupText.CodePointString(c));
                            break;
                    }

                    break;
                }

            case JsoupTs.RcdataLt:
                if (Matches('/'))
                {
                    AdvanceTransition(JsoupTs.RcdataEndTagOpen);
                }
                else
                {
                    EmitRune('<');
                    Transition(JsoupTs.Rcdata);
                }

                break;
            case JsoupTs.RcdataEndTagOpen:
                ReadEndTag(JsoupTs.RcdataEndTagName, JsoupTs.Rcdata);
                break;
            case JsoupTs.RcdataEndTagName:
                HandleDataEndTag(JsoupTs.Rcdata);
                break;
            case JsoupTs.RawtextLt:
                if (Matches('/'))
                {
                    AdvanceTransition(JsoupTs.RawtextEndTagOpen);
                }
                else
                {
                    EmitRune('<');
                    Transition(JsoupTs.Rawtext);
                }

                break;
            case JsoupTs.RawtextEndTagOpen:
                ReadEndTag(JsoupTs.RawtextEndTagName, JsoupTs.Rawtext);
                break;
            case JsoupTs.RawtextEndTagName:
                HandleDataEndTag(JsoupTs.Rawtext);
                break;
            case JsoupTs.ScriptLt:
                switch (Cur())
                {
                    case '/':
                        Advance();
                        Transition(JsoupTs.ScriptEndTagOpen);
                        break;
                    case '!':
                        Advance();
                        EmitStr("<!");
                        Transition(JsoupTs.ScriptEscapeStart);
                        break;
                    default:
                        EmitRune('<');
                        Transition(JsoupTs.ScriptData);
                        break;
                }

                break;
            case JsoupTs.ScriptEndTagOpen:
                ReadEndTag(JsoupTs.ScriptEndTagName, JsoupTs.ScriptData);
                break;
            case JsoupTs.ScriptEndTagName:
                HandleDataEndTag(JsoupTs.ScriptData);
                break;
            case JsoupTs.ScriptEscapeStart:
                if (Matches('-'))
                {
                    EmitRune('-');
                    AdvanceTransition(JsoupTs.ScriptEscapeStartDash);
                }
                else
                {
                    Transition(JsoupTs.ScriptData);
                }

                break;
            case JsoupTs.ScriptEscapeStartDash:
                if (Matches('-'))
                {
                    EmitRune('-');
                    AdvanceTransition(JsoupTs.ScriptEscapedDashDash);
                }
                else
                {
                    Transition(JsoupTs.ScriptData);
                }

                break;
            case JsoupTs.ScriptEscaped:
                if (IsEmpty())
                {
                    Transition(JsoupTs.Data);
                    return;
                }

                switch (Cur())
                {
                    case '-':
                        EmitRune('-');
                        AdvanceTransition(JsoupTs.ScriptEscapedDash);
                        break;
                    case '<':
                        AdvanceTransition(JsoupTs.ScriptEscapedLt);
                        break;
                    case Nul:
                        Advance();
                        EmitRune(Repl);
                        break;
                    default:
                        EmitStr(ConsumeToAny('-', '<', Nul));
                        break;
                }

                break;
            case JsoupTs.ScriptEscapedDash:
                {
                    if (IsEmpty())
                    {
                        Transition(JsoupTs.Data);
                        return;
                    }

                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptEscapedDashDash);
                            break;
                        case '<':
                            Transition(JsoupTs.ScriptEscapedLt);
                            break;
                        case Nul:
                            EmitRune(Repl);
                            Transition(JsoupTs.ScriptEscaped);
                            break;
                        default:
                            EmitRune(c);
                            Transition(JsoupTs.ScriptEscaped);
                            break;
                    }

                    break;
                }

            case JsoupTs.ScriptEscapedDashDash:
                {
                    if (IsEmpty())
                    {
                        Transition(JsoupTs.Data);
                        return;
                    }

                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            EmitRune(c);
                            break;
                        case '<':
                            Transition(JsoupTs.ScriptEscapedLt);
                            break;
                        case '>':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptData);
                            break;
                        case Nul:
                            EmitRune(Repl);
                            Transition(JsoupTs.ScriptEscaped);
                            break;
                        default:
                            EmitRune(c);
                            Transition(JsoupTs.ScriptEscaped);
                            break;
                    }

                    break;
                }

            case JsoupTs.ScriptEscapedLt:
                if (MatchesAsciiAlpha())
                {
                    CreateTempBuffer();
                    dataBuffer.Append(JsoupText.Lower(JsoupText.CodePointString(Cur())));
                    EmitRune('<');
                    EmitRune(Cur());
                    AdvanceTransition(JsoupTs.ScriptDoubleEscapeStart);
                }
                else if (Matches('/'))
                {
                    AdvanceTransition(JsoupTs.ScriptEscapedEndTagOpen);
                }
                else
                {
                    EmitRune('<');
                    Transition(JsoupTs.ScriptEscaped);
                }

                break;
            case JsoupTs.ScriptEscapedEndTagOpen:
                ReadEndTag(JsoupTs.ScriptEscapedEndTagName, JsoupTs.ScriptEscaped);
                break;
            case JsoupTs.ScriptEscapedEndTagName:
                HandleDataEndTag(JsoupTs.ScriptEscaped);
                break;
            case JsoupTs.ScriptDoubleEscapeStart:
                HandleDataDoubleEscapeTag(JsoupTs.ScriptDoubleEscaped, JsoupTs.ScriptEscaped);
                break;
            case JsoupTs.ScriptDoubleEscaped:
                {
                    var c = Cur();
                    switch (c)
                    {
                        case '-':
                            EmitRune(c);
                            AdvanceTransition(JsoupTs.ScriptDoubleEscapedDash);
                            break;
                        case '<':
                            EmitRune(c);
                            AdvanceTransition(JsoupTs.ScriptDoubleEscapedLt);
                            break;
                        case Nul:
                            Advance();
                            EmitRune(Repl);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            EmitStr(ConsumeToAny('-', '<', Nul));
                            break;
                    }

                    break;
                }

            case JsoupTs.ScriptDoubleEscapedDash:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptDoubleEscapedDashDash);
                            break;
                        case '<':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptDoubleEscapedLt);
                            break;
                        case Nul:
                            EmitRune(Repl);
                            Transition(JsoupTs.ScriptDoubleEscaped);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            EmitRune(c);
                            Transition(JsoupTs.ScriptDoubleEscaped);
                            break;
                    }

                    break;
                }

            case JsoupTs.ScriptDoubleEscapedDashDash:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            EmitRune(c);
                            break;
                        case '<':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptDoubleEscapedLt);
                            break;
                        case '>':
                            EmitRune(c);
                            Transition(JsoupTs.ScriptData);
                            break;
                        case Nul:
                            EmitRune(Repl);
                            Transition(JsoupTs.ScriptDoubleEscaped);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            EmitRune(c);
                            Transition(JsoupTs.ScriptDoubleEscaped);
                            break;
                    }

                    break;
                }

            case JsoupTs.ScriptDoubleEscapedLt:
                if (Matches('/'))
                {
                    EmitRune('/');
                    CreateTempBuffer();
                    AdvanceTransition(JsoupTs.ScriptDoubleEscapeEnd);
                }
                else
                {
                    Transition(JsoupTs.ScriptDoubleEscaped);
                }

                break;
            case JsoupTs.ScriptDoubleEscapeEnd:
                HandleDataDoubleEscapeTag(JsoupTs.ScriptEscaped, JsoupTs.ScriptDoubleEscaped);
                break;
            case JsoupTs.BeforeAttrName:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            break;
                        case '/':
                            Transition(JsoupTs.SelfClosing);
                            break;
                        case '>':
                            EmitTagPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            Unconsume();
                            tagPending.NewAttribute();
                            Transition(JsoupTs.AttrName);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        case '"':
                        case '\'':
                        case '=':
                            tagPending.NewAttribute();
                            tagPending.AttrName.AppendCp(c);
                            Transition(JsoupTs.AttrName);
                            break;
                        default:
                            tagPending.NewAttribute();
                            Unconsume();
                            Transition(JsoupTs.AttrName);
                            break;
                    }

                    break;
                }

            case JsoupTs.AttrName:
                {
                    var name = ConsumeWhile(static ch => ch is not ('\t' or '\n' or '\f' or '\r' or ' ' or '"' or '\'' or '/' or '<' or '=' or '>' or '?'));
                    tagPending.AttrName.Append(name.Replace('\0', '\uFFFD'));
                    var c = Consume();
                    switch (c)
                    {
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            Transition(JsoupTs.AfterAttrName);
                            break;
                        case '/':
                            Transition(JsoupTs.SelfClosing);
                            break;
                        case '=':
                            Transition(JsoupTs.BeforeAttrValue);
                            break;
                        case '>':
                            EmitTagPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default: // " ' < ? 以及其它：并入属性名
                            tagPending.AttrName.AppendCp(c);
                            break;
                    }

                    break;
                }

            case JsoupTs.AfterAttrName:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            break;
                        case '/':
                            Transition(JsoupTs.SelfClosing);
                            break;
                        case '=':
                            Transition(JsoupTs.BeforeAttrValue);
                            break;
                        case '>':
                            EmitTagPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            tagPending.AttrName.AppendCp(Repl);
                            Transition(JsoupTs.AttrName);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        case '"':
                        case '\'':
                        case '<':
                            tagPending.NewAttribute();
                            tagPending.AttrName.AppendCp(c);
                            Transition(JsoupTs.AttrName);
                            break;
                        default:
                            tagPending.NewAttribute();
                            Unconsume();
                            Transition(JsoupTs.AttrName);
                            break;
                    }

                    break;
                }

            case JsoupTs.BeforeAttrValue:
                switch (Cur())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Advance();
                        break;
                    case '"':
                        Advance();
                        Transition(JsoupTs.AttrValueDouble);
                        break;
                    case '\'':
                        Advance();
                        Transition(JsoupTs.AttrValueSingle);
                        break;
                    case Eof:
                        EmitEof();
                        Transition(JsoupTs.Data);
                        break;
                    case '>':
                        Advance();
                        EmitTagPending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Transition(JsoupTs.AttrValueUnquoted);
                        break;
                }

                break;
            case JsoupTs.AttrValueDouble:
                QuotedAttrValue('"');
                break;
            case JsoupTs.AttrValueSingle:
                QuotedAttrValue('\'');
                break;
            case JsoupTs.AttrValueUnquoted:
                {
                    var v = ConsumeWhile(static ch => ch is not (Nul or '\t' or '\n' or '\f' or '\r' or ' ' or '"' or '&' or '\'' or '<' or '=' or '>' or '`'));
                    if (v.Length > 0)
                    {
                        tagPending.AttrValue.Append(v);
                    }

                    var c = Consume();
                    switch (c)
                    {
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            Transition(JsoupTs.BeforeAttrName);
                            break;
                        case '&':
                            {
                                var rf = CharRef('>', true);
                                if (rf is not null)
                                {
                                    AppendAttrCps(rf);
                                }
                                else
                                {
                                    tagPending.AttrValue.AppendCp('&');
                                }

                                break;
                            }

                        case '>':
                            EmitTagPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            tagPending.AttrValue.AppendCp(Repl);
                            break;
                        case Eof:
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            tagPending.AttrValue.AppendCp(c);
                            break;
                    }

                    break;
                }

            case JsoupTs.AfterAttrValueQuoted:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Transition(JsoupTs.BeforeAttrName);
                        break;
                    case '/':
                        Transition(JsoupTs.SelfClosing);
                        break;
                    case '>':
                        EmitTagPending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Unconsume();
                        Transition(JsoupTs.BeforeAttrName);
                        break;
                }

                break;
            case JsoupTs.SelfClosing:
                switch (Consume())
                {
                    case '>':
                        tagPending.SelfClosing = true;
                        EmitTagPending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Unconsume();
                        Transition(JsoupTs.BeforeAttrName);
                        break;
                }

                break;
            case JsoupTs.BogusComment:
                {
                    commentPending.Data.Append(ConsumeToAny('>', Nul));
                    if (Cur() == Nul)
                    {
                        Advance();
                        commentPending.Data.AppendCp(Repl);
                        return;
                    }

                    var next = Cur();
                    if (next is '>' or Eof)
                    {
                        Consume();
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                    }

                    break;
                }

            case JsoupTs.MarkupDeclOpen:
                if (MatchConsume("--"))
                {
                    CreateCommentPending();
                    Transition(JsoupTs.CommentStart);
                }
                else if (MatchConsumeIgnoreCase("DOCTYPE"))
                {
                    Transition(JsoupTs.Doctype);
                }
                else if (MatchConsume("[CDATA["))
                {
                    if (IsCdataAllowed())
                    {
                        CreateTempBuffer();
                        Transition(JsoupTs.CdataSection);
                    }
                    else
                    {
                        CreateBogusCommentPending();
                        commentPending.Data.Append("[CDATA[");
                        Transition(JsoupTs.BogusComment);
                    }
                }
                else
                {
                    CreateBogusCommentPending();
                    Transition(JsoupTs.BogusComment);
                }

                break;
            case JsoupTs.PiOpen:
                if (MatchesAsciiAlpha() || Matches('_'))
                {
                    CreatePiPending();
                    Transition(JsoupTs.PiTarget);
                }
                else if (IsEmpty())
                {
                    EmitEof();
                }
                else
                {
                    CreateBogusCommentPending();
                    commentPending.Data.AppendCp('?');
                    Transition(JsoupTs.BogusComment);
                }

                break;
            case JsoupTs.PiTarget:
                {
                    var c = Cur();
                    if (JsoupText.IsWs(c) || c == '?' || c == '>')
                    {
                        var target = piPending.Target.Val();
                        if (JsoupText.EqualFold(target, "xml") || JsoupText.EqualFold(target, "xml-stylesheet"))
                        {
                            CreateBogusCommentPending();
                            commentPending.Data.Append("?" + target);
                            Transition(JsoupTs.BogusComment);
                        }
                        else
                        {
                            Transition(JsoupTs.AfterPiTarget);
                        }
                    }
                    else if (IsEmpty())
                    {
                        EmitEof();
                    }
                    else if (IsHtmlPiTargetChar(c))
                    {
                        piPending.Target.AppendCp(Consume());
                    }
                    else
                    {
                        CreateBogusCommentPending();
                        commentPending.Data.Append("?" + piPending.Target.Val());
                        Transition(JsoupTs.BogusComment);
                    }

                    break;
                }

            case JsoupTs.AfterPiTarget:
                if (JsoupText.IsWs(Cur()))
                {
                    Advance();
                }
                else
                {
                    Transition(JsoupTs.PiData);
                }

                break;
            case JsoupTs.PiData:
                {
                    var c = Cur();
                    if (c == '?')
                    {
                        Advance();
                        Transition(JsoupTs.PiQuestionable);
                    }
                    else if (c == '>')
                    {
                        Advance();
                        Transition(JsoupTs.Data);
                        EmitPiPending();
                    }
                    else if (IsEmpty())
                    {
                        EmitEof();
                    }
                    else
                    {
                        piPending.Data.AppendCp(Consume());
                    }

                    break;
                }

            case JsoupTs.PiQuestionable:
                if (Matches('>'))
                {
                    Advance();
                    Transition(JsoupTs.Data);
                    EmitPiPending();
                }
                else if (IsEmpty())
                {
                    EmitEof();
                }
                else
                {
                    piPending.Data.AppendCp('?');
                    Transition(JsoupTs.PiData);
                }

                break;
            case JsoupTs.CommentStart:
                switch (Consume())
                {
                    case '-':
                        Transition(JsoupTs.CommentStartDash);
                        break;
                    case Nul:
                        commentPending.Data.AppendCp(Repl);
                        Transition(JsoupTs.Comment);
                        break;
                    case '>':
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Unconsume();
                        Transition(JsoupTs.Comment);
                        break;
                }

                break;
            case JsoupTs.CommentStartDash:
                switch (Cur())
                {
                    case '-':
                        Advance();
                        Transition(JsoupTs.CommentEnd);
                        break;
                    case '>':
                        Advance();
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        commentPending.Data.AppendCp('-');
                        Transition(JsoupTs.Comment);
                        break;
                }

                break;
            case JsoupTs.Comment:
                switch (Cur())
                {
                    case '-':
                        AdvanceTransition(JsoupTs.CommentEndDash);
                        break;
                    case Nul:
                        Advance();
                        commentPending.Data.AppendCp(Repl);
                        break;
                    case Eof:
                        EmitCommentPending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        commentPending.Data.Append(ConsumeToAny('-', Nul));
                        break;
                }

                break;
            case JsoupTs.CommentEndDash:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            Transition(JsoupTs.CommentEnd);
                            break;
                        case Nul:
                            commentPending.Data.Append("-\uFFFD");
                            Transition(JsoupTs.Comment);
                            break;
                        case Eof:
                            EmitCommentPending();
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            commentPending.Data.Append("-");
                            commentPending.Data.AppendCp(c);
                            Transition(JsoupTs.Comment);
                            break;
                    }

                    break;
                }

            case JsoupTs.CommentEnd:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '>':
                            EmitCommentPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            commentPending.Data.Append("--\uFFFD");
                            Transition(JsoupTs.Comment);
                            break;
                        case '!':
                            Transition(JsoupTs.CommentEndBang);
                            break;
                        case '-':
                            commentPending.Data.AppendCp('-');
                            break;
                        case Eof:
                            EmitCommentPending();
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            commentPending.Data.Append("--");
                            commentPending.Data.AppendCp(c);
                            Transition(JsoupTs.Comment);
                            break;
                    }

                    break;
                }

            case JsoupTs.CommentEndBang:
                {
                    var c = Consume();
                    switch (c)
                    {
                        case '-':
                            commentPending.Data.Append("--!");
                            Transition(JsoupTs.CommentEndDash);
                            break;
                        case '>':
                            EmitCommentPending();
                            Transition(JsoupTs.Data);
                            break;
                        case Nul:
                            commentPending.Data.Append("--!\uFFFD");
                            Transition(JsoupTs.Comment);
                            break;
                        case Eof:
                            EmitCommentPending();
                            Transition(JsoupTs.Data);
                            break;
                        default:
                            commentPending.Data.Append("--!");
                            commentPending.Data.AppendCp(c);
                            Transition(JsoupTs.Comment);
                            break;
                    }

                    break;
                }

            default:
                StepDoctype();
                break;
        }
    }

    /// <summary>对应 AttributeValue_doubleQuoted / singleQuoted。</summary>
    private void QuotedAttrValue(int quote)
    {
        var v = ConsumeToAny(Nul, '&', quote);
        if (v.Length > 0)
        {
            tagPending.AttrValue.Append(v);
        }
        else
        {
            tagPending.EmptyAttrV = true;
        }

        var c = Consume();
        if (c == quote)
        {
            Transition(JsoupTs.AfterAttrValueQuoted);
            return;
        }

        switch (c)
        {
            case '&':
                {
                    var rf = CharRef(quote, true);
                    if (rf is not null)
                    {
                        AppendAttrCps(rf);
                    }
                    else
                    {
                        tagPending.AttrValue.AppendCp('&');
                    }

                    break;
                }

            case Nul:
                tagPending.AttrValue.AppendCp(Repl);
                break;
            case Eof:
                Transition(JsoupTs.Data);
                break;
            default:
                tagPending.AttrValue.AppendCp(c);
                break;
        }
    }

    private void AppendAttrCps(int[] cps)
    {
        foreach (var cp in cps)
        {
            tagPending.AttrValue.AppendCp(cp);
        }
    }

    private void Quirk()
    {
        doctypePending.ForceQuirks = true;
        EmitDoctypePending();
        Transition(JsoupTs.Data);
    }

    private void StepDoctype()
    {
        var d = doctypePending;
        switch (State)
        {
            case JsoupTs.Doctype:
                switch (Cur())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        AdvanceTransition(JsoupTs.BeforeDoctypeName);
                        break;
                    case '>':
                        Transition(JsoupTs.BeforeDoctypeName);
                        break;
                    case Eof:
                        CreateDoctypePending();
                        doctypePending.ForceQuirks = true;
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Transition(JsoupTs.BeforeDoctypeName);
                        break;
                }

                break;
            case JsoupTs.BeforeDoctypeName:
                if (MatchesAsciiAlpha())
                {
                    CreateDoctypePending();
                    Transition(JsoupTs.DoctypeName);
                    return;
                }

                switch (Cur())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Advance();
                        break;
                    case Nul:
                        CreateDoctypePending();
                        doctypePending.DtName.AppendCp(Repl);
                        AdvanceTransition(JsoupTs.DoctypeName);
                        break;
                    case '>':
                        CreateDoctypePending();
                        doctypePending.ForceQuirks = true;
                        Advance();
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        CreateDoctypePending();
                        doctypePending.ForceQuirks = true;
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        CreateDoctypePending();
                        doctypePending.DtName.AppendCp(Cur());
                        AdvanceTransition(JsoupTs.DoctypeName);
                        break;
                }

                break;
            case JsoupTs.DoctypeName:
                {
                    if (MatchesAsciiAlpha())
                    {
                        d.DtName.Append(ConsumeLetterSequence());
                        return;
                    }

                    var c = Consume();
                    switch (c)
                    {
                        case '>':
                            EmitDoctypePending();
                            Transition(JsoupTs.Data);
                            break;
                        case '\t':
                        case '\n':
                        case '\r':
                        case '\f':
                        case ' ':
                            Transition(JsoupTs.AfterDoctypeName);
                            break;
                        case Nul:
                            d.DtName.AppendCp(Repl);
                            break;
                        case Eof:
                            Quirk();
                            break;
                        default:
                            d.DtName.AppendCp(c);
                            break;
                    }

                    break;
                }

            case JsoupTs.AfterDoctypeName:
                if (IsEmpty())
                {
                    Quirk();
                }
                else if (MatchesAny('\t', '\n', '\r', '\f', ' '))
                {
                    Advance();
                }
                else if (Matches('>'))
                {
                    EmitDoctypePending();
                    AdvanceTransition(JsoupTs.Data);
                }
                else if (MatchConsumeIgnoreCase("PUBLIC"))
                {
                    d.PubSys = "PUBLIC";
                    Transition(JsoupTs.AfterDoctypePublicKeyword);
                }
                else if (MatchConsumeIgnoreCase("SYSTEM"))
                {
                    d.PubSys = "SYSTEM";
                    Transition(JsoupTs.AfterDoctypeSystemKeyword);
                }
                else
                {
                    d.ForceQuirks = true;
                    Transition(JsoupTs.BogusDoctype);
                }

                break;
            case JsoupTs.AfterDoctypePublicKeyword:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Transition(JsoupTs.BeforeDoctypePublicId);
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypePublicIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypePublicIdSingle);
                        break;
                    case '>':
                    case Eof:
                        Quirk();
                        break;
                    default:
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.BeforeDoctypePublicId:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypePublicIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypePublicIdSingle);
                        break;
                    case '>':
                    case Eof:
                        Quirk();
                        break;
                    default:
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.DoctypePublicIdDouble:
                DoctypeId(d.PubId, '"', JsoupTs.AfterDoctypePublicId);
                break;
            case JsoupTs.DoctypePublicIdSingle:
                DoctypeId(d.PubId, '\'', JsoupTs.AfterDoctypePublicId);
                break;
            case JsoupTs.AfterDoctypePublicId:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Transition(JsoupTs.BetweenPubAndSys);
                        break;
                    case '>':
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypeSystemIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypeSystemIdSingle);
                        break;
                    case Eof:
                        Quirk();
                        break;
                    default:
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.BetweenPubAndSys:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        break;
                    case '>':
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypeSystemIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypeSystemIdSingle);
                        break;
                    case Eof:
                        Quirk();
                        break;
                    default: // 含 '['
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.AfterDoctypeSystemKeyword:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        Transition(JsoupTs.BeforeDoctypeSystemId);
                        break;
                    case '>':
                    case Eof:
                        Quirk();
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypeSystemIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypeSystemIdSingle);
                        break;
                    default:
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.BeforeDoctypeSystemId:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        break;
                    case '"':
                        Transition(JsoupTs.DoctypeSystemIdDouble);
                        break;
                    case '\'':
                        Transition(JsoupTs.DoctypeSystemIdSingle);
                        break;
                    case '>':
                    case Eof:
                        Quirk();
                        break;
                    default:
                        Unconsume();
                        d.ForceQuirks = true;
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.DoctypeSystemIdDouble:
                DoctypeId(d.SysId, '"', JsoupTs.AfterDoctypeSystemId);
                break;
            case JsoupTs.DoctypeSystemIdSingle:
                DoctypeId(d.SysId, '\'', JsoupTs.AfterDoctypeSystemId);
                break;
            case JsoupTs.AfterDoctypeSystemId:
                switch (Consume())
                {
                    case '\t':
                    case '\n':
                    case '\r':
                    case '\f':
                    case ' ':
                        break;
                    case '>':
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        Quirk();
                        break;
                    default: // 含 '['：不强制怪异模式
                        Unconsume();
                        Transition(JsoupTs.BogusDoctype);
                        break;
                }

                break;
            case JsoupTs.BogusDoctype:
                switch (Cur())
                {
                    case '>':
                        Advance();
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    case Eof:
                        EmitDoctypePending();
                        Transition(JsoupTs.Data);
                        break;
                    default:
                        Advance();
                        break;
                }

                break;
            case JsoupTs.CdataSection:
                {
                    dataBuffer.Append(ConsumeToAny(']', Nul));
                    if (Cur() == Nul)
                    {
                        dataBuffer.AppendCp(Consume());
                        return;
                    }

                    if (MatchConsume("]]>") || IsEmpty())
                    {
                        var tok = new JsoupToken(JsoupTokType.Char) { IsCData = true };
                        var s = dataBuffer.Val();
                        tok.Data.Set(s);
                        tok.HasNull = s.Contains('\0', StringComparison.Ordinal);
                        EmitToken(tok);
                        Transition(JsoupTs.Data);
                    }
                    else if (Matches(']'))
                    {
                        dataBuffer.AppendCp(Consume());
                    }

                    break;
                }
        }
    }

    /// <summary>对应 DoctypePublicIdentifier_*、DoctypeSystemIdentifier_* 四个引号状态。</summary>
    private void DoctypeId(JsoupBuf id, int quote, JsoupTs after)
    {
        var c = Consume();
        if (c == quote)
        {
            Transition(after);
            return;
        }

        switch (c)
        {
            case Nul:
                id.AppendCp(Repl);
                break;
            case '>':
            case Eof:
                doctypePending.ForceQuirks = true;
                EmitDoctypePending();
                Transition(JsoupTs.Data);
                break;
            default:
                id.AppendCp(c);
                break;
        }
    }
}
