using System.Buffers;
using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>XML 根元素的命名空间与本地名；无命名空间时 <see cref="NamespaceUri"/> 为空串。</summary>
internal readonly record struct XmlName(string NamespaceUri, string LocalName);

/// <summary>
/// 对应 Tika 的 <c>XmlRootExtractor</c>：Java 用 JDK 内置的 Xerces SAX 解析器（开启命名空间、实体解析器返回空），
/// 读到第一个 startElement 就中止，取其 (namespaceURI, localName)。解析器在序言里遇到任何致命错误
/// （格式错误的声明、序言里的文本、未绑定的前缀、重复属性等）都不会产生根元素，结果为空。
/// <para>
/// .NET 没有等价的「读到根元素就停」的解析器（<see cref="System.Xml.XmlReader"/> 的错误条件与 Xerces 不同），
/// 这里手写序言与根元素起始标签的解析，错误条件按 Xerces 的行为取舍（与 Go 版 xml_root.go 一致）；
/// 字符集处理：BOM、无 BOM 的 UTF-16、<c>encoding</c> 声明对 UTF-8 与单字节编码的区分。
/// </para>
/// </summary>
internal static class XmlRootExtractor
{
    private static readonly Regex DeclEncodingPeek = new(
        @"\A<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:""[^""]*""|'[^']*')[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*[""']([A-Za-z][A-Za-z0-9._-]*)[""']",
        RegexOptions.CultureInvariant);

    // encoding 声明里按「ASCII 兼容、逐字节处理」对待的已知编码（Java 都支持）：
    // 根元素名等 ASCII 内容不受影响，非 ASCII 字节通常只出现在注释、属性值里。
    private static readonly HashSet<string> SingleByteEncodings = new(StringComparer.Ordinal)
    {
        "us-ascii", "ascii", "latin1", "iso-latin-1", "l1", "cp1252", "cp1251", "cp1250",
        "koi8-r", "koi8-u", "gbk", "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr",
        "windows-31j", "ms932",
    };

    private static readonly HashSet<string> MultiByteEncodings = new(StringComparer.Ordinal)
    {
        "gbk", "gb2312", "gb18030", "big5", "shift_jis", "shift-jis", "sjis", "euc-jp", "euc-kr", "windows-31j", "ms932",
    };

    private static readonly HashSet<string> ShiftJisEncodings = new(StringComparer.Ordinal)
    {
        "shift_jis", "shift-jis", "sjis", "windows-31j", "ms932",
    };

    /// <summary>
    /// 对应 XmlRootExtractor.extractRootElement(byte[])：字符转换失败时把数据截成一半重试，直到没有非法字符或数据耗尽。
    /// 取不到根元素返回 false。
    /// </summary>
    public static bool TryExtract(ReadOnlySpan<byte> data, out XmlName root)
    {
        while (true)
        {
            var status = ExtractOnce(data, out root);
            if (status == XmlStatus.Malformed)
            {
                var newLen = data.Length / 2;
                if (newLen % 2 == 1)
                {
                    newLen--;
                }
                if (newLen > 0)
                {
                    data = data[..newLen];
                    continue;
                }
                root = default;
                return false;
            }
            if (status != XmlStatus.Ok)
            {
                root = default;
                return false;
            }
            return true;
        }
    }

    /// <summary>
    /// 近似解码 GBK、Big5、Shift_JIS、EUC 系列：前导字节加合法尾字节得到一个汉字（取 U+4E00，它是合法的名字字符；
    /// 非 Shift_JIS 的 A1-A9 前导字节是符号区，取 U+2022），其余高位字节不合法，得到 U+FFFD。
    /// 根元素与声明都是 ASCII，只有名字里夹杂的高位字节会受影响。
    /// </summary>
    private static List<int> DecodeMultiByte(ReadOnlySpan<byte> body, string encoding)
    {
        var shiftJis = ShiftJisEncodings.Contains(encoding);
        var output = new List<int>(body.Length);
        for (var i = 0; i < body.Length; i++)
        {
            var b = body[i];
            if (b < 0x80)
            {
                output.Add(b);
                continue;
            }
            var lead = b is >= 0x81 and <= 0xFE;
            if (shiftJis)
            {
                lead = b is (>= 0x81 and <= 0x9F) or (>= 0xE0 and <= 0xFC);
            }
            if (lead && i + 1 < body.Length && body[i + 1] >= 0x40 && body[i + 1] != 0x7F && body[i + 1] != 0xFF)
            {
                // 前导字节 A1-A9 是符号区（标点、制表符等），不是名字字符
                output.Add((!shiftJis && b is >= 0xA1 and <= 0xA9) ? 0x2022 : 0x4E00);
                i++;
                continue;
            }
            output.Add(0xFFFD);
        }
        return output;
    }

    private static bool IsSingleByteEncoding(string encoding)
    {
        return encoding.StartsWith("iso-8859-", StringComparison.Ordinal) ||
            encoding.StartsWith("windows-125", StringComparison.Ordinal) ||
            encoding.StartsWith("iso8859-", StringComparison.Ordinal) ||
            SingleByteEncodings.Contains(encoding);
    }

    /// <summary>判断前 4 个字节是否是 UCS-4（含 BOM）或 EBCDIC 的 <c>&lt;?xm</c> 开头。</summary>
    private static bool IsUcs4Start(ReadOnlySpan<byte> d)
    {
        if (d.Length < 4)
        {
            return false;
        }
        var h = ((uint)d[0] << 24) | ((uint)d[1] << 16) | ((uint)d[2] << 8) | d[3];
        return h is 0x0000003C or 0x3C000000 or 0x00003C00 or 0x003C0000 or 0x0000FEFF or 0xFFFE0000 or 0x4C6FA794;
    }

    private static XmlStatus ExtractOnce(ReadOnlySpan<byte> data, out XmlName root)
    {
        root = default;
        var kind = EncodingKind.Utf8;
        var body = data;
        if (IsUcs4Start(data))
        {
            // UCS-4 / EBCDIC 起始字节：不支持
            return XmlStatus.Fatal;
        }
        if (data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF)
        {
            body = data[3..];
        }
        else if (data.Length >= 2 && data[0] == 0xFE && data[1] == 0xFF)
        {
            kind = EncodingKind.Utf16BE;
            body = data[2..];
        }
        else if (data.Length >= 2 && data[0] == 0xFF && data[1] == 0xFE)
        {
            kind = EncodingKind.Utf16LE;
            body = data[2..];
        }
        else if (data.Length >= 4 && data[0] == 0x00 && data[1] == 0x3C && data[2] == 0x00 && data[3] == 0x3F)
        {
            kind = EncodingKind.Utf16BE;
        }
        else if (data.Length >= 4 && data[0] == 0x3C && data[1] == 0x00 && data[2] == 0x3F && data[3] == 0x00)
        {
            kind = EncodingKind.Utf16LE;
        }

        var declEncoding = string.Empty;
        if (kind == EncodingKind.Utf8)
        {
            var head = body.Length > 300 ? body[..300] : body;
            var m = DeclEncodingPeek.Match(Encoding.Latin1.GetString(head));
            if (m.Success)
            {
                declEncoding = m.Groups[1].Value.ToLowerInvariant();
                if (IsSingleByteEncoding(declEncoding))
                {
                    kind = EncodingKind.Latin1;
                }
            }
        }

        var scanner = new Scanner();
        switch (kind)
        {
            case EncodingKind.Utf16LE:
            case EncodingKind.Utf16BE:
                if (!DecodeUtf16(body, kind, scanner))
                {
                    return XmlStatus.Malformed;
                }
                break;
            case EncodingKind.Latin1:
                if (MultiByteEncodings.Contains(declEncoding))
                {
                    scanner.Chars = DecodeMultiByte(body, declEncoding);
                }
                else
                {
                    scanner.Chars = new List<int>(body.Length);
                    foreach (var b in body)
                    {
                        scanner.Chars.Add(b);
                    }
                }
                break;
            default:
                if (!DecodeUtf8(body, declEncoding, scanner))
                {
                    return XmlStatus.Malformed;
                }
                break;
        }
        scanner.Kind = kind;
        return scanner.Parse(out root);
    }

    private static bool DecodeUtf16(ReadOnlySpan<byte> body, EncodingKind kind, Scanner scanner)
    {
        if (body.Length % 2 == 1)
        {
            // UTF16Reader 读到奇数个字节会抛 CharConversionException（Tika 随后把数据截半重试）
            return false;
        }
        var units = new char[body.Length / 2];
        for (var i = 0; i + 1 < body.Length; i += 2)
        {
            units[i / 2] = kind == EncodingKind.Utf16LE
                ? (char)(body[i] | (body[i + 1] << 8))
                : (char)((body[i] << 8) | body[i + 1]);
        }
        scanner.Chars = new List<int>(units.Length);
        for (var i = 0; i < units.Length; i++)
        {
            var c = units[i];
            if (char.IsHighSurrogate(c) && i + 1 < units.Length && char.IsLowSurrogate(units[i + 1]))
            {
                scanner.Chars.Add(char.ConvertToUtf32(c, units[i + 1]));
                i++;
            }
            else if (char.IsSurrogate(c))
            {
                // 孤立的代理项：UTF16Reader 抛 CharConversionException，与 UTF-8 的惰性规则一致
                if (scanner.Chars.Count < 5)
                {
                    return false;
                }
                scanner.BadTail = true;
                break;
            }
            else
            {
                scanner.Chars.Add(c);
            }
        }
        return true;
    }

    private static bool DecodeUtf8(ReadOnlySpan<byte> body, string declEncoding, Scanner scanner)
    {
        var lenient = declEncoding.Length > 0 && declEncoding != "utf-8";
        scanner.Chars = new List<int>(body.Length);
        var i = 0;
        while (i < body.Length)
        {
            var status = Rune.DecodeFromUtf8(body[i..], out var rune, out var consumed);
            if (status != OperationStatus.Done)
            {
                if (lenient)
                {
                    // 声明的编码不是严格的 "UTF-8"（例如 utf8）时 Xerces 用 InputStreamReader，非法字节变成 U+FFFD
                    scanner.Chars.Add(0xFFFD);
                    i++;
                    continue;
                }
                // 解码是惰性的：非法字节之前的内容照常解析，只有解析推进到这里才抛 CharConversionException；
                // 但前 4 个字符是编码探测时一次读完的，非法字节落在其中（含紧跟其后的第 5 个字符位置）会立即失败
                if (scanner.Chars.Count < 5)
                {
                    return false;
                }
                scanner.BadTail = true;
                break;
            }
            scanner.Chars.Add(rune.Value);
            i += consumed;
        }
        return true;
    }

    private enum EncodingKind
    {
        Utf8,
        Utf16LE,
        Utf16BE,
        Latin1,
    }

    /// <summary>对应 Go 里的 error 值：成功、致命错误（取不到根元素）、字符转换失败（Tika 截半重试）。</summary>
    internal enum XmlStatus
    {
        Ok,
        Fatal,
        Malformed,
    }

    /// <summary>在解码后的字符序列上解析序言与根元素的起始标签。</summary>
    private sealed class Scanner
    {
        private int _pos;

        // 为真时（DOCTYPE 带 SYSTEM 或 PUBLIC），解析器不会因未声明的实体报致命错误
        private bool _externalDtd;

        private bool _hasDoctype;

        // 记录内部子集声明的通用实体：true 表示可以出现在属性值里（内部实体且不含 <），false 表示外部或含 <，引用它是致命错误
        private Dictionary<string, bool>? _entities;

        // 记录声明过的参数实体的替换文本
        private Dictionary<string, string>? _peValues;

        // 为真时按 XML 1.1 处理：允许 xmlns:p=""，不接受以冒号开头的元素名
        private bool _version11;

        // 为真（standalone="yes"）时，即使有外部子集，未声明的实体引用也是致命错误
        private bool _standalone;

        public List<int> Chars { get; set; } = [];

        public EncodingKind Kind { get; set; }

        /// <summary>序列之后还有非法字节：读到末尾说明解析器会撞上字符转换错误。</summary>
        public bool BadTail { get; set; }

        public XmlStatus Parse(out XmlName root)
        {
            var status = ParseDocument(out root);
            if (status != XmlStatus.Ok && BadTail && _pos >= Chars.Count)
            {
                // 解析在非法字节处被迫停下：Tika 把数据截半后重试
                status = XmlStatus.Malformed;
            }
            return status;
        }

        private XmlStatus Fail()
        {
            return _pos >= Chars.Count && BadTail ? XmlStatus.Malformed : XmlStatus.Fatal;
        }

        private int At(int offset)
        {
            return _pos + offset < Chars.Count ? Chars[_pos + offset] : -1;
        }

        private bool HasPrefix(string p)
        {
            for (var i = 0; i < p.Length; i++)
            {
                if (At(i) != p[i])
                {
                    return false;
                }
            }
            return true;
        }

        private static bool IsSpace(int r)
        {
            return r is ' ' or '\t' or '\r' or '\n';
        }

        private static bool IsXmlChar(int r)
        {
            return r is 0x9 or 0xA or 0xD or (>= 0x20 and <= 0xD7FF) or (>= 0xE000 and <= 0xFFFD) or (>= 0x10000 and <= 0x10FFFF);
        }

        /// <summary>
        /// 判断名字的起始字符。XML 1.0 下 Xerces 用 XMLChar 的字符表（第 2 版的字母定义，Unicode 2.0 时代），
        /// 补充平面的字符不算；XML 1.1 下用第 5 版的区间表。
        /// </summary>
        private bool IsNameStart(int r)
        {
            if (!_version11)
            {
                return (XmlCharTable.Flags(r) & XmlCharTable.MaskNameStart) != 0;
            }
            return r is ':' or '_' or (>= 'A' and <= 'Z') or (>= 'a' and <= 'z') or (>= 0xC0 and <= 0xD6) or
                (>= 0xD8 and <= 0xF6) or (>= 0xF8 and <= 0x2FF) or (>= 0x370 and <= 0x37D) or (>= 0x37F and <= 0x1FFF) or
                (>= 0x200C and <= 0x200D) or (>= 0x2070 and <= 0x218F) or (>= 0x2C00 and <= 0x2FEF) or
                (>= 0x3001 and <= 0xD7FF) or (>= 0xF900 and <= 0xFDCF) or (>= 0xFDF0 and <= 0xFFFD) or
                (>= 0x10000 and <= 0xEFFFF);
        }

        private bool IsNameChar(int r)
        {
            if (!_version11)
            {
                return (XmlCharTable.Flags(r) & XmlCharTable.MaskName) != 0;
            }
            return IsNameStart(r) || r is '-' or '.' or (>= '0' and <= '9') or 0xB7 or (>= 0x300 and <= 0x36F) or
                (>= 0x203F and <= 0x2040);
        }

        private int SkipSpace()
        {
            var n = 0;
            while (_pos < Chars.Count && IsSpace(Chars[_pos]))
            {
                _pos++;
                n++;
            }
            return n;
        }

        private string ToText(int start, int end)
        {
            var sb = new StringBuilder(end - start);
            for (var i = start; i < end; i++)
            {
                AppendCodePoint(sb, Chars[i]);
            }
            return sb.ToString();
        }

        private static void AppendCodePoint(StringBuilder sb, int cp)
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

        private string ParseName()
        {
            var start = _pos;
            if (_pos >= Chars.Count || !IsNameStart(Chars[_pos]))
            {
                return string.Empty;
            }
            while (_pos < Chars.Count && IsNameChar(Chars[_pos]))
            {
                _pos++;
            }
            return ToText(start, _pos);
        }

        /// <summary>读取带引号的字面量，返回内容；内容里不能有同种引号。</summary>
        private bool Quoted(out string value)
        {
            value = string.Empty;
            var q = At(0);
            if (q is not ('"' or '\''))
            {
                return false;
            }
            _pos++;
            var start = _pos;
            while (_pos < Chars.Count)
            {
                var c = Chars[_pos];
                if (c == q)
                {
                    value = ToText(start, _pos);
                    _pos++;
                    return true;
                }
                if (!IsXmlChar(c))
                {
                    return false;
                }
                _pos++;
            }
            return false;
        }

        /// <summary>读取 PUBLIC 标识符的第一个字面量：只允许 PubidChar（XMLChar 的 MASK_PUBID）。</summary>
        private bool QuotedPubid()
        {
            var q = At(0);
            if (q is not ('"' or '\''))
            {
                return false;
            }
            _pos++;
            while (_pos < Chars.Count)
            {
                var c = Chars[_pos];
                if (c == q)
                {
                    _pos++;
                    return true;
                }
                if ((XmlCharTable.Flags(c) & XmlCharTable.MaskPubId) == 0)
                {
                    return false;
                }
                _pos++;
            }
            return false;
        }

        private bool Expect(char c)
        {
            if (At(0) == c)
            {
                _pos++;
                return true;
            }
            return false;
        }

        private XmlStatus ParseDocument(out XmlName root)
        {
            root = default;
            if (HasPrefix("<?xml") && IsSpace(At(5)))
            {
                var status = ParseXmlDecl();
                if (status != XmlStatus.Ok)
                {
                    return status;
                }
            }
            while (true)
            {
                SkipSpace();
                if (_pos >= Chars.Count)
                {
                    return Fail();
                }
                XmlStatus step;
                if (HasPrefix("<?"))
                {
                    step = ParsePi();
                }
                else if (HasPrefix("<!--"))
                {
                    step = ParseComment();
                }
                else if (HasPrefix("<!DOCTYPE") && !_hasDoctype)
                {
                    step = ParseDoctype();
                }
                else if (At(0) == '<' && IsNameStart(At(1)))
                {
                    return ParseStartTag(out root);
                }
                else
                {
                    return Fail();
                }
                if (step != XmlStatus.Ok)
                {
                    return step;
                }
            }
        }

        private XmlStatus ParseXmlDecl()
        {
            _pos += 5;
            SkipSpace();
            if (!HasPrefix("version"))
            {
                return XmlStatus.Fatal;
            }
            _pos += 7;
            SkipSpace();
            if (!Expect('='))
            {
                return XmlStatus.Fatal;
            }
            SkipSpace();
            if (!Quoted(out var version) || (version != "1.0" && version != "1.1"))
            {
                return XmlStatus.Fatal;
            }
            _version11 = version == "1.1";
            var sawSpace = SkipSpace() > 0;
            if (sawSpace && HasPrefix("encoding"))
            {
                _pos += 8;
                SkipSpace();
                if (!Expect('='))
                {
                    return XmlStatus.Fatal;
                }
                SkipSpace();
                if (!Quoted(out var enc) || enc.Length == 0 || !ValidEncodingName(enc))
                {
                    return XmlStatus.Fatal;
                }
                if (!CheckEncoding(enc.ToLowerInvariant()))
                {
                    return XmlStatus.Fatal;
                }
                sawSpace = SkipSpace() > 0;
            }
            if (sawSpace && HasPrefix("standalone"))
            {
                _pos += 10;
                SkipSpace();
                if (!Expect('='))
                {
                    return XmlStatus.Fatal;
                }
                SkipSpace();
                if (!Quoted(out var v) || (v != "yes" && v != "no"))
                {
                    return XmlStatus.Fatal;
                }
                _standalone = v == "yes";
                SkipSpace();
            }
            if (!HasPrefix("?>"))
            {
                return XmlStatus.Fatal;
            }
            _pos += 2;
            return XmlStatus.Ok;
        }

        private static bool ValidEncodingName(string enc)
        {
            for (var i = 0; i < enc.Length; i++)
            {
                var c = enc[i];
                var letter = c is (>= 'A' and <= 'Z') or (>= 'a' and <= 'z');
                if (i == 0 && !letter)
                {
                    return false;
                }
                if (!letter && c is not ((>= '0' and <= '9') or '.' or '_' or '-'))
                {
                    return false;
                }
            }
            return true;
        }

        /// <summary>校验 encoding 声明与实际探测到的字节序是否相容。</summary>
        private bool CheckEncoding(string enc)
        {
            switch (Kind)
            {
                case EncodingKind.Utf16LE:
                case EncodingKind.Utf16BE:
                    return enc is "utf-16" or "utf-16le" or "utf-16be" or "iso-10646-ucs-2" or "ucs-2";
                case EncodingKind.Latin1:
                    return true;
                default:
                    return enc is "utf-8" or "utf8";
            }
        }

        private XmlStatus ParsePi()
        {
            _pos += 2;
            var target = ParseName();
            if (target.Length == 0 || string.Equals(target, "xml", StringComparison.OrdinalIgnoreCase))
            {
                return XmlStatus.Fatal;
            }
            if (HasPrefix("?>"))
            {
                _pos += 2;
                return XmlStatus.Ok;
            }
            if (SkipSpace() == 0)
            {
                return XmlStatus.Fatal;
            }
            while (_pos < Chars.Count)
            {
                if (HasPrefix("?>"))
                {
                    _pos += 2;
                    return XmlStatus.Ok;
                }
                if (!IsXmlChar(Chars[_pos]))
                {
                    return XmlStatus.Fatal;
                }
                _pos++;
            }
            return Fail();
        }

        private XmlStatus ParseComment()
        {
            _pos += 4;
            while (_pos < Chars.Count)
            {
                var c = Chars[_pos];
                if (c == '-' && At(1) == '-')
                {
                    if (At(2) == '>')
                    {
                        _pos += 3;
                        return XmlStatus.Ok;
                    }
                    return XmlStatus.Fatal;
                }
                if (!IsXmlChar(c))
                {
                    return XmlStatus.Fatal;
                }
                _pos++;
            }
            return Fail();
        }

        private XmlStatus ParseDoctype()
        {
            _pos += 9;
            if (SkipSpace() == 0 || ParseName().Length == 0)
            {
                return XmlStatus.Fatal;
            }
            _hasDoctype = true;
            SkipSpace();
            if (HasPrefix("SYSTEM"))
            {
                _externalDtd = true;
                _pos += 6;
                if (SkipSpace() == 0 || !Quoted(out _))
                {
                    return XmlStatus.Fatal;
                }
            }
            else if (HasPrefix("PUBLIC"))
            {
                _externalDtd = true;
                _pos += 6;
                if (SkipSpace() == 0 || !QuotedPubid() || SkipSpace() == 0 || !Quoted(out _))
                {
                    return XmlStatus.Fatal;
                }
            }
            SkipSpace();
            if (At(0) == '[')
            {
                _pos++;
                var status = SkipInternalSubset();
                if (status != XmlStatus.Ok)
                {
                    return status;
                }
                SkipSpace();
            }
            return Expect('>') ? XmlStatus.Ok : Fail();
        }

        /// <summary>
        /// 解析 DOCTYPE 的内部子集：只接受空白、参数实体引用、注释、处理指令和四种标记声明，
        /// 其它内容（例如游离的引号）是致命错误；同时记录声明过的通用实体名，供属性值里的 <c>&amp;name;</c> 校验。
        /// </summary>
        private XmlStatus SkipInternalSubset()
        {
            while (_pos < Chars.Count)
            {
                SkipSpace();
                XmlStatus step;
                if (At(0) == ']')
                {
                    _pos++;
                    return XmlStatus.Ok;
                }
                if (At(0) == '%')
                {
                    _pos++;
                    var name = ParseName();
                    if (name.Length == 0 || !Expect(';'))
                    {
                        return XmlStatus.Fatal;
                    }
                    // 参数实体的替换文本必须本身是合法的标记声明（这里只认空串或以 < 开头），否则是致命错误
                    if (_peValues is null || !_peValues.TryGetValue(name, out var v))
                    {
                        return XmlStatus.Fatal;
                    }
                    var trimmed = v.Trim();
                    if (trimmed.Length != 0 && !trimmed.StartsWith('<'))
                    {
                        return XmlStatus.Fatal;
                    }
                    continue;
                }
                if (HasPrefix("<!--"))
                {
                    step = ParseComment();
                }
                else if (HasPrefix("<?"))
                {
                    step = ParsePi();
                }
                else if (HasPrefix("<!ENTITY"))
                {
                    step = ParseEntityDecl();
                }
                else if (HasPrefix("<!ELEMENT") || HasPrefix("<!ATTLIST") || HasPrefix("<!NOTATION"))
                {
                    _pos += 2;
                    step = SkipDeclaration();
                }
                else
                {
                    return Fail();
                }
                if (step != XmlStatus.Ok)
                {
                    return step;
                }
            }
            return Fail();
        }

        /// <summary>解析 <c>&lt;!ENTITY ...&gt;</c>，记录实体名与是否可以出现在属性值里。</summary>
        private XmlStatus ParseEntityDecl()
        {
            _pos += 8;
            if (SkipSpace() == 0)
            {
                return XmlStatus.Fatal;
            }
            var parameter = Expect('%');
            if (parameter && SkipSpace() == 0)
            {
                return XmlStatus.Fatal;
            }
            var name = ParseName();
            if (name.Length == 0 || SkipSpace() == 0)
            {
                return XmlStatus.Fatal;
            }
            var value = string.Empty;
            var external = true;
            var c = At(0);
            if (c is '"' or '\'')
            {
                if (!Quoted(out value))
                {
                    return XmlStatus.Fatal;
                }
                external = false;
            }
            if (parameter)
            {
                _peValues ??= new Dictionary<string, string>(StringComparer.Ordinal);
                _peValues[name] = value;
            }
            else
            {
                _entities ??= new Dictionary<string, bool>(StringComparer.Ordinal);
                _entities.TryAdd(name, !external && !value.Contains('<', StringComparison.Ordinal));
            }
            return SkipDeclaration();
        }

        /// <summary>跳到标记声明结尾的 <c>&gt;</c>，引号里的 <c>&gt;</c> 不算。</summary>
        private XmlStatus SkipDeclaration()
        {
            while (_pos < Chars.Count)
            {
                var c = Chars[_pos];
                if (c == '>')
                {
                    _pos++;
                    return XmlStatus.Ok;
                }
                if (c is '"' or '\'')
                {
                    _pos++;
                    while (_pos < Chars.Count && Chars[_pos] != c)
                    {
                        _pos++;
                    }
                    if (_pos >= Chars.Count)
                    {
                        return Fail();
                    }
                    _pos++;
                    continue;
                }
                if (!IsXmlChar(c))
                {
                    return XmlStatus.Fatal;
                }
                _pos++;
            }
            return Fail();
        }

        private XmlStatus ParseStartTag(out XmlName root)
        {
            root = default;
            _pos++; // <
            var qname = ParseName();
            var attrs = new List<(string Prefix, string Local, string Value)>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            while (true)
            {
                var hadSpace = SkipSpace() > 0;
                if (_pos >= Chars.Count)
                {
                    return Fail();
                }
                if (At(0) == '>')
                {
                    _pos++;
                    break;
                }
                if (At(0) == '/' && At(1) == '>')
                {
                    _pos += 2;
                    break;
                }
                if (!hadSpace)
                {
                    return XmlStatus.Fatal;
                }
                var attrName = ParseName();
                if (attrName.Length == 0)
                {
                    return XmlStatus.Fatal;
                }
                SkipSpace();
                if (!Expect('='))
                {
                    return Fail();
                }
                SkipSpace();
                var status = ParseAttrValue(out var value);
                if (status != XmlStatus.Ok)
                {
                    return status;
                }
                if (!seen.Add(attrName))
                {
                    return XmlStatus.Fatal;
                }
                if (!SplitQName(attrName, out var prefix, out var local))
                {
                    return XmlStatus.Fatal;
                }
                attrs.Add((prefix, local, value));
            }

            const string XmlNs = "http://www.w3.org/XML/1998/namespace";
            const string XmlnsNs = "http://www.w3.org/2000/xmlns/";
            var bindings = new Dictionary<string, string>(StringComparer.Ordinal) { ["xml"] = XmlNs };
            var defaultNs = string.Empty;
            foreach (var (prefix, local, value) in attrs)
            {
                if (prefix.Length == 0 && local == "xmlns")
                {
                    if (value is XmlNs or XmlnsNs)
                    {
                        return XmlStatus.Fatal;
                    }
                    defaultNs = value;
                }
                else if (prefix == "xmlns")
                {
                    if (local == "xmlns" || (value.Length == 0 && !_version11) || value == XmlnsNs || (local == "xml") != (value == XmlNs))
                    {
                        return XmlStatus.Fatal;
                    }
                    if (value.Length == 0)
                    {
                        // XML 1.1：取消前缀绑定
                        bindings.Remove(local);
                    }
                    else
                    {
                        bindings[local] = value;
                    }
                }
            }

            // 带前缀的属性必须绑定；展开后同名的属性视为重复
            var expanded = new HashSet<(string Ns, string Local)>();
            foreach (var (prefix, local, _) in attrs)
            {
                if (prefix.Length == 0)
                {
                    if (local == "xmlns")
                    {
                        continue;
                    }
                    if (!expanded.Add((string.Empty, local)))
                    {
                        return XmlStatus.Fatal;
                    }
                    continue;
                }
                if (prefix == "xmlns")
                {
                    continue;
                }
                if (!bindings.TryGetValue(prefix, out var uri))
                {
                    return XmlStatus.Fatal;
                }
                if (!expanded.Add((uri, local)))
                {
                    return XmlStatus.Fatal;
                }
            }

            if (!SplitQName(qname, out var rootPrefix, out var rootLocal))
            {
                return XmlStatus.Fatal;
            }
            if (rootPrefix.Length == 0)
            {
                root = new XmlName(defaultNs, rootLocal);
                return XmlStatus.Ok;
            }
            if (!bindings.TryGetValue(rootPrefix, out var rootUri))
            {
                return XmlStatus.Fatal;
            }
            root = new XmlName(rootUri, rootLocal);
            return XmlStatus.Ok;
        }

        /// <summary>把 <c>prefix:local</c> 拆开；多个冒号、空前缀或空本地名都是命名空间错误。</summary>
        private bool SplitQName(string q, out string prefix, out string local)
        {
            var i = q.IndexOf(':', StringComparison.Ordinal);
            if (i < 0)
            {
                prefix = string.Empty;
                local = q;
                return true;
            }
            if (i == 0)
            {
                // XML 1.0：Xerces 把以冒号开头的名字整体当作无前缀的本地名；XML 1.1 则报错
                prefix = string.Empty;
                local = q;
                return !_version11;
            }
            prefix = q[..i];
            local = q[(i + 1)..];
            if (prefix.Length == 0 || local.Length == 0 || local.Contains(':', StringComparison.Ordinal))
            {
                prefix = string.Empty;
                local = string.Empty;
                return false;
            }
            return true;
        }

        /// <summary>
        /// 读取属性值：不允许 <c>&lt;</c>，实体引用认预定义的五个、字符引用和内部子集声明过的实体；DOCTYPE 带外部子集时放过未声明的实体。
        /// </summary>
        private XmlStatus ParseAttrValue(out string value)
        {
            value = string.Empty;
            var q = At(0);
            if (q is not ('"' or '\''))
            {
                return Fail();
            }
            _pos++;
            var sb = new StringBuilder();
            while (_pos < Chars.Count)
            {
                var c = Chars[_pos];
                if (c == q)
                {
                    _pos++;
                    value = sb.ToString();
                    return XmlStatus.Ok;
                }
                if (c == '<')
                {
                    return XmlStatus.Fatal;
                }
                if (c == '&')
                {
                    var status = ParseReference(out var text);
                    if (status != XmlStatus.Ok)
                    {
                        return status;
                    }
                    sb.Append(text);
                    continue;
                }
                if (!IsXmlChar(c))
                {
                    return XmlStatus.Fatal;
                }
                AppendCodePoint(sb, c);
                _pos++;
            }
            return Fail();
        }

        private XmlStatus ParseReference(out string text)
        {
            text = string.Empty;
            _pos++; // &
            if (At(0) == '#')
            {
                _pos++;
                var radix = 10;
                if (At(0) == 'x')
                {
                    radix = 16;
                    _pos++;
                }
                var v = 0;
                var digits = 0;
                while (_pos < Chars.Count)
                {
                    var c = Chars[_pos];
                    var d = -1;
                    if (c is >= '0' and <= '9')
                    {
                        d = c - '0';
                    }
                    else if (radix == 16 && c is >= 'a' and <= 'f')
                    {
                        d = c - 'a' + 10;
                    }
                    else if (radix == 16 && c is >= 'A' and <= 'F')
                    {
                        d = c - 'A' + 10;
                    }
                    if (d < 0)
                    {
                        break;
                    }
                    v = (v * radix) + d;
                    digits++;
                    _pos++;
                    if (v > 0x10FFFF)
                    {
                        return XmlStatus.Fatal;
                    }
                }
                if (digits == 0 || !Expect(';') || !IsXmlChar(v))
                {
                    return XmlStatus.Fatal;
                }
                text = char.ConvertFromUtf32(v);
                return XmlStatus.Ok;
            }
            var name = ParseName();
            if (name.Length == 0 || !Expect(';'))
            {
                return XmlStatus.Fatal;
            }
            switch (name)
            {
                case "lt":
                    text = "<";
                    return XmlStatus.Ok;
                case "gt":
                    text = ">";
                    return XmlStatus.Ok;
                case "amp":
                    text = "&";
                    return XmlStatus.Ok;
                case "quot":
                    text = "\"";
                    return XmlStatus.Ok;
                case "apos":
                    text = "'";
                    return XmlStatus.Ok;
                default:
                    break;
            }
            if (_entities is not null && _entities.TryGetValue(name, out var allowed))
            {
                return allowed ? XmlStatus.Ok : XmlStatus.Fatal;
            }
            return _externalDtd && !_standalone ? XmlStatus.Ok : XmlStatus.Fatal;
        }
    }
}
