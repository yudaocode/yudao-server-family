using System.Globalization;
using System.Text;

namespace Yudao.Framework.ApiLog;

/// <summary>
/// ApiAccessLogFilter#sanitizeJson：按 Jackson 2.21.4 的默认配置把请求体解析成树、递归删除敏感键再紧凑输出
/// （规则与用例取自 Go <c>apilog.SanitizeJSON</c>，Go 已逐条对照 Jackson 实跑）：
/// <list type="bullet">
/// <item>只读根值，之后的内容不再解析，但根值是数字或 true/false/null 时后面须是空白；</item>
/// <item>空白只认空格、\t、\n、\r；不认注释、单引号、未加引号的键、尾逗号、前导零、+1、.5、1.、NaN；</item>
/// <item>重复的键保留第一次出现的位置、取最后的值（ObjectNode 用 LinkedHashMap）；</item>
/// <item>整数原样输出（-0 输出 0）；浮点按 double 解析后用 Java Double#toString 的格式输出，溢出为 "Infinity" 字符串；</item>
/// <item>深度上限 1000、数字 1000 位、键名 50000 个码元、字符串 20000000 个码元，超出即解析失败。</item>
/// </list>
/// 请求体按 UTF-8 解码（非法字节换成 U+FFFD）；为空或解析失败时返回 null。
/// </summary>
internal static class JacksonSanitizer
{
    private const int MaxDepth = 1000;
    private const int MaxNumberLength = 1000;
    private const int MaxNameLength = 50_000;
    private const int MaxStringLength = 20_000_000;

    public static string? Sanitize(byte[]? body, string[]? extra)
    {
        if (body is null || body.Length == 0)
        {
            return null;
        }
        var parser = new Parser(Encoding.UTF8.GetString(body));
        var root = parser.ParseRoot();
        if (root is null)
        {
            return null;
        }
        SanitizeNode(root, extra);
        var builder = new StringBuilder();
        WriteNode(builder, root);
        return builder.ToString();
    }

    private static void SanitizeNode(Node node, string[]? extra)
    {
        switch (node.Kind)
        {
            case NodeKind.Array:
                foreach (var item in node.Items)
                {
                    SanitizeNode(item, extra);
                }
                break;
            case NodeKind.Object:
                for (var i = node.Keys.Count - 1; i >= 0; i--)
                {
                    if (ApiLogParams.IsSanitizeKey(node.Keys[i], extra))
                    {
                        node.Keys.RemoveAt(i);
                        node.Items.RemoveAt(i);
                    }
                }
                foreach (var item in node.Items)
                {
                    SanitizeNode(item, extra);
                }
                break;
        }
    }

    private static void WriteNode(StringBuilder builder, Node node)
    {
        switch (node.Kind)
        {
            case NodeKind.Object:
                builder.Append('{');
                for (var i = 0; i < node.Keys.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(',');
                    }
                    JavaJsonText.Write(builder, node.Keys[i]);
                    builder.Append(':');
                    WriteNode(builder, node.Items[i]);
                }
                builder.Append('}');
                break;
            case NodeKind.Array:
                builder.Append('[');
                for (var i = 0; i < node.Items.Count; i++)
                {
                    if (i > 0)
                    {
                        builder.Append(',');
                    }
                    WriteNode(builder, node.Items[i]);
                }
                builder.Append(']');
                break;
            case NodeKind.String:
                JavaJsonText.Write(builder, node.Text);
                break;
            default:
                builder.Append(node.Text);
                break;
        }
    }

    private enum NodeKind
    {
        Object,
        Array,
        String,

        /// <summary>数字、true、false、null、"Infinity" 等直接输出的文本。</summary>
        Raw,
    }

    private sealed class Node(NodeKind kind, string text = "")
    {
        public NodeKind Kind { get; } = kind;

        public string Text { get; } = text;

        public List<string> Keys { get; } = [];

        public List<Node> Items { get; } = [];
    }

    private sealed class ParseFailure : Exception;

    private sealed class Parser(string source)
    {
        private int _pos;
        private int _depth;

        public Node? ParseRoot()
        {
            try
            {
                if (!SkipWhitespace())
                {
                    return null;
                }
                var node = ParseValue();
                // ReaderBasedJsonParser#_verifyRootSpace：根值是数字、true、false、null 时后面必须是空白或结束
                if (node.Kind == NodeKind.Raw && _pos < source.Length && !IsJacksonSpace(source[_pos]))
                {
                    return null;
                }
                return node;
            }
            catch (ParseFailure)
            {
                return null;
            }
        }

        private static bool IsJacksonSpace(char c) => c is ' ' or '\t' or '\n' or '\r';

        private bool SkipWhitespace()
        {
            while (_pos < source.Length && IsJacksonSpace(source[_pos]))
            {
                _pos++;
            }
            return _pos < source.Length;
        }

        private Node ParseValue()
        {
            if (_pos >= source.Length)
            {
                throw new ParseFailure();
            }
            var c = source[_pos];
            return c switch
            {
                '{' => ParseObject(),
                '[' => ParseArray(),
                '"' => new Node(NodeKind.String, ParseString(MaxStringLength)),
                't' => ParseLiteral("true"),
                'f' => ParseLiteral("false"),
                'n' => ParseLiteral("null"),
                '-' or (>= '0' and <= '9') => ParseNumber(),
                _ => throw new ParseFailure(),
            };
        }

        private void Enter()
        {
            if (++_depth > MaxDepth)
            {
                throw new ParseFailure();
            }
        }

        private Node ParseObject()
        {
            Enter();
            _pos++;
            var node = new Node(NodeKind.Object);
            if (!SkipWhitespace())
            {
                throw new ParseFailure();
            }
            if (source[_pos] == '}')
            {
                _pos++;
                _depth--;
                return node;
            }
            var index = new Dictionary<string, int>(StringComparer.Ordinal);
            while (true)
            {
                if (!SkipWhitespace() || source[_pos] != '"')
                {
                    throw new ParseFailure();
                }
                var key = ParseString(MaxNameLength);
                if (!SkipWhitespace() || source[_pos] != ':')
                {
                    throw new ParseFailure();
                }
                _pos++;
                if (!SkipWhitespace())
                {
                    throw new ParseFailure();
                }
                var value = ParseValue();
                if (index.TryGetValue(key, out var at))
                {
                    // LinkedHashMap#put：位置不变，值替换
                    node.Items[at] = value;
                }
                else
                {
                    index[key] = node.Keys.Count;
                    node.Keys.Add(key);
                    node.Items.Add(value);
                }
                if (!SkipWhitespace())
                {
                    throw new ParseFailure();
                }
                switch (source[_pos++])
                {
                    case ',':
                        continue;
                    case '}':
                        _depth--;
                        return node;
                    default:
                        throw new ParseFailure();
                }
            }
        }

        private Node ParseArray()
        {
            Enter();
            _pos++;
            var node = new Node(NodeKind.Array);
            if (!SkipWhitespace())
            {
                throw new ParseFailure();
            }
            if (source[_pos] == ']')
            {
                _pos++;
                _depth--;
                return node;
            }
            while (true)
            {
                if (!SkipWhitespace())
                {
                    throw new ParseFailure();
                }
                node.Items.Add(ParseValue());
                if (!SkipWhitespace())
                {
                    throw new ParseFailure();
                }
                switch (source[_pos++])
                {
                    case ',':
                        continue;
                    case ']':
                        _depth--;
                        return node;
                    default:
                        throw new ParseFailure();
                }
            }
        }

        /// <summary>true/false/null：之后紧跟 Java 标识符字符时报 Unrecognized token。</summary>
        private Node ParseLiteral(string word)
        {
            if (_pos + word.Length > source.Length || string.CompareOrdinal(source, _pos, word, 0, word.Length) != 0)
            {
                throw new ParseFailure();
            }
            var end = _pos + word.Length;
            if (end < source.Length && IsJavaIdentifierPart(source, end))
            {
                throw new ParseFailure();
            }
            _pos = end;
            return new Node(NodeKind.Raw, word);
        }

        /// <summary>Java Character#isJavaIdentifierPart。</summary>
        private static bool IsJavaIdentifierPart(string text, int index)
        {
            var c = text[index];
            if (c is '$' or '_' || c <= '\u0008' || (c >= '\u000E' && c <= '\u001B') || (c >= '\u007F' && c <= '\u009F'))
            {
                return true;
            }
            var category = char.IsSurrogatePair(text, index)
                ? CharUnicodeInfo.GetUnicodeCategory(char.ConvertToUtf32(text, index))
                : CharUnicodeInfo.GetUnicodeCategory(c);
            return category is UnicodeCategory.UppercaseLetter or UnicodeCategory.LowercaseLetter or UnicodeCategory.TitlecaseLetter
                or UnicodeCategory.ModifierLetter or UnicodeCategory.OtherLetter or UnicodeCategory.DecimalDigitNumber
                or UnicodeCategory.LetterNumber or UnicodeCategory.NonSpacingMark or UnicodeCategory.SpacingCombiningMark
                or UnicodeCategory.ConnectorPunctuation or UnicodeCategory.CurrencySymbol or UnicodeCategory.Format;
        }

        private string ParseString(int limit)
        {
            _pos++;
            var builder = new StringBuilder();
            while (true)
            {
                if (_pos >= source.Length)
                {
                    throw new ParseFailure();
                }
                var c = source[_pos++];
                if (c == '"')
                {
                    if (builder.Length > limit)
                    {
                        throw new ParseFailure();
                    }
                    return builder.ToString();
                }
                if (c < ' ')
                {
                    throw new ParseFailure();
                }
                if (c != '\\')
                {
                    builder.Append(c);
                    continue;
                }
                if (_pos >= source.Length)
                {
                    throw new ParseFailure();
                }
                var escape = source[_pos++];
                switch (escape)
                {
                    case '"' or '\\' or '/':
                        builder.Append(escape);
                        break;
                    case 'b':
                        builder.Append('\b');
                        break;
                    case 'f':
                        builder.Append('\f');
                        break;
                    case 'n':
                        builder.Append('\n');
                        break;
                    case 'r':
                        builder.Append('\r');
                        break;
                    case 't':
                        builder.Append('\t');
                        break;
                    case 'u':
                        if (_pos + 4 > source.Length
                            || !ushort.TryParse(source.AsSpan(_pos, 4), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out var unit))
                        {
                            throw new ParseFailure();
                        }
                        _pos += 4;
                        builder.Append((char)unit);
                        break;
                    default:
                        throw new ParseFailure();
                }
            }
        }

        private int Digits()
        {
            var start = _pos;
            while (_pos < source.Length && source[_pos] is >= '0' and <= '9')
            {
                _pos++;
            }
            return _pos - start;
        }

        private Node ParseNumber()
        {
            var start = _pos;
            if (source[_pos] == '-')
            {
                _pos++;
            }
            var intStart = _pos;
            var intLength = Digits();
            if (intLength == 0 || (intLength > 1 && source[intStart] == '0'))
            {
                throw new ParseFailure();
            }
            var floating = false;
            int fracLength = 0, expLength = 0;
            if (_pos < source.Length && source[_pos] == '.')
            {
                floating = true;
                _pos++;
                if ((fracLength = Digits()) == 0)
                {
                    throw new ParseFailure();
                }
            }
            if (_pos < source.Length && source[_pos] is 'e' or 'E')
            {
                floating = true;
                _pos++;
                if (_pos < source.Length && source[_pos] is '+' or '-')
                {
                    _pos++;
                }
                if ((expLength = Digits()) == 0)
                {
                    throw new ParseFailure();
                }
            }
            if (intLength + fracLength + expLength > MaxNumberLength)
            {
                throw new ParseFailure();
            }
            var literal = source[start.._pos];
            if (!floating)
            {
                return new Node(NodeKind.Raw, literal == "-0" ? "0" : literal);
            }
            var value = double.Parse(literal, NumberStyles.Float, CultureInfo.InvariantCulture);
            if (double.IsInfinity(value))
            {
                // Jackson 默认 QUOTE_NON_NUMERIC_NUMBERS：非有限的 double 输出成字符串
                return new Node(NodeKind.Raw, value > 0 ? "\"Infinity\"" : "\"-Infinity\"");
            }
            return new Node(NodeKind.Raw, JavaJsonText.DoubleString(value));
        }
    }
}
