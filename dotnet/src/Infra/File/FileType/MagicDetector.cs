using System.Buffers;
using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>MagicDetector</c>：在字节流的偏移区间里查找固定字节、带掩码的字节或正则。
/// 载入完成后只读，可并发求值。
/// </summary>
internal sealed class MagicDetector
{
    /// <summary>对应 MagicDetector 里正则类型固定读取的窗口大小（8KB）。</summary>
    private const int RegexMagicLength = 8 * 1024;

    private readonly bool _isRegex;
    private readonly bool _ignoreCase;
    private readonly int _window;
    private readonly byte[] _pattern;
    private readonly byte[] _mask;
    private readonly int _offsetBegin;
    private readonly int _offsetEnd;
    private readonly Regex? _regex;

    /// <summary>
    /// 对应 MagicDetector 构造器：pattern 先按 mask 取位，长度取 pattern 与 mask 的较大者。
    /// <paramref name="pattern"/> 为 null 时按 Java 抛出异常（值或类型缺失）。
    /// </summary>
    public MagicDetector(byte[]? pattern, byte[]? mask, bool isRegex, bool ignoreCase, int begin, int end)
    {
        if (pattern is null)
        {
            throw new ArgumentException("filetype: Magic match pattern is null");
        }
        if (begin < 0 || end < begin)
        {
            throw new ArgumentException($"filetype: Invalid offset range: [{begin},{end}]");
        }
        _isRegex = isRegex;
        _ignoreCase = ignoreCase;
        _offsetBegin = begin;
        _offsetEnd = end;
        Length = Math.Max(pattern.Length, mask?.Length ?? 0);
        _window = isRegex ? RegexMagicLength : Length;
        _mask = new byte[Length];
        _pattern = new byte[Length];
        for (var i = 0; i < Length; i++)
        {
            _mask[i] = mask is not null && i < mask.Length ? mask[i] : (byte)0xFF;
            _pattern[i] = i < pattern.Length ? (byte)(pattern[i] & _mask[i]) : (byte)0;
        }
        if (isRegex)
        {
            // Java 里是 new String(pattern, UTF_8)；非法字节按替换字符处理
            _regex = RegexUtils.CompileLookingAt(Encoding.UTF8.GetString(_pattern));
        }
    }

    /// <summary>对应 MagicDetector.getLength：模式的字节数（正则类型是正则文本的字节数，不是 8KB 窗口）。</summary>
    public int Length { get; }

    /// <summary>
    /// 对应 MagicDetector.parse：offset 形如 <c>0</c> 或 <c>0:8192</c>，value 与 mask 按 kind 解码。
    /// </summary>
    public static MagicDetector Parse(string kind, string? offset, string? value, string? mask)
    {
        var start = 0;
        var end = 0;
        if (offset is not null)
        {
            var colon = offset.IndexOf(':', StringComparison.Ordinal);
            if (colon == -1)
            {
                start = ParseInt(offset);
                end = start;
            }
            else
            {
                start = ParseInt(offset[..colon]);
                end = ParseInt(offset[(colon + 1)..]);
            }
        }
        var pattern = DecodeValue(value, kind);
        var maskBytes = mask is null ? null : DecodeValue(mask, kind);
        return new MagicDetector(pattern, maskBytes, kind == "regex", kind == "stringignorecase", start, end);
    }

    private static int ParseInt(string s)
    {
        return (int)StringUtils.ParseInteger(s, 10, int.MinValue, int.MaxValue);
    }

    /// <summary>
    /// 对应 MagicDetector.decodeValue：按类型把 XML 里的文本值解码成字节。值缺失或类型未知时返回 null（由构造器报错）。
    /// </summary>
    private static byte[]? DecodeValue(string? value, string kind)
    {
        if (value is null)
        {
            return null;
        }
        var tmp = value;
        var radix = 8;
        if (value.StartsWith("0x", StringComparison.Ordinal))
        {
            tmp = value[2..];
            radix = 16;
        }
        // 不用 switch：标签超过 6 个的字符串 switch 会让编译器在 Infra 程序集里生成 <PrivateImplementationDetails>，
        // 而架构测试 SystemOnlyUsesInfraApi 按类型全名比较依赖，会把它误判成 System 依赖了 Infra 的非 Api 类型
        if (kind is "string" or "regex" or "unicodeLE" or "unicodeBE")
        {
            return DecodeString(value, kind);
        }
        if (kind == "stringignorecase")
        {
            return DecodeString(StringUtils.ToLowerEnglish(value), kind);
        }
        if (kind == "byte")
        {
            return Encoding.UTF8.GetBytes(tmp);
        }
        if (kind is "host16" or "little16")
        {
            var i = StringUtils.ParseInteger(tmp, radix, int.MinValue, int.MaxValue);
            return [(byte)(i & 0xFF), (byte)(i >> 8)];
        }
        if (kind == "big16")
        {
            var i = StringUtils.ParseInteger(tmp, radix, int.MinValue, int.MaxValue);
            return [(byte)(i >> 8), (byte)(i & 0xFF)];
        }
        if (kind is "host32" or "little32")
        {
            var i = StringUtils.ParseInteger(tmp, radix, long.MinValue, long.MaxValue);
            return [(byte)i, (byte)(i >> 8), (byte)(i >> 16), (byte)(i >> 24)];
        }
        if (kind == "big32")
        {
            var i = StringUtils.ParseInteger(tmp, radix, long.MinValue, long.MaxValue);
            return [(byte)(i >> 24), (byte)(i >> 16), (byte)(i >> 8), (byte)i];
        }
        return null;
    }

    /// <summary>
    /// 对应 MagicDetector.decodeString：支持 <c>0x</c> 十六进制串，以及 <c>\\</c>、<c>\xHH</c>、<c>\r</c>、<c>\n</c> 和八进制转义；
    /// 其它反斜杠序列按 Java 原实现处理（例如 <c>\t</c> 会得到一个 0 字节再接字母 t）。
    /// </summary>
    private static byte[] DecodeString(string value, string kind)
    {
        if (value.StartsWith("0x", StringComparison.Ordinal))
        {
            var vals = new byte[(value.Length - 2) / 2];
            for (var i = 0; i < vals.Length; i++)
            {
                vals[i] = (byte)StringUtils.ParseInteger(value.Substring(2 + (i * 2), 2), 16, int.MinValue, int.MaxValue);
            }
            return vals;
        }

        var chars = new List<ushort>(value.Length);
        for (var i = 0; i < value.Length; i++)
        {
            if (value[i] != '\\')
            {
                chars.Add(value[i]);
                continue;
            }
            if (i + 1 >= value.Length)
            {
                throw new FormatException("filetype: magic 值以反斜杠结尾");
            }
            switch (value[i + 1])
            {
                case '\\':
                    chars.Add('\\');
                    i++;
                    break;
                case 'x':
                    if (i + 4 > value.Length)
                    {
                        throw new FormatException("filetype: magic 值的 \\x 转义不完整");
                    }
                    chars.Add((ushort)StringUtils.ParseInteger(value.Substring(i + 2, 2), 16, int.MinValue, int.MaxValue));
                    i += 3;
                    break;
                case 'r':
                    chars.Add('\r');
                    i++;
                    break;
                case 'n':
                    chars.Add('\n');
                    i++;
                    break;
                default:
                    {
                        var j = i + 1;
                        while (j < i + 4 && j < value.Length && StringUtils.IsDigit(value[j]))
                        {
                            j++;
                        }
                        // Short.decode("0" + digits)：八进制，取低 8 位；出现 8、9 时 Java 抛 NumberFormatException
                        var n = StringUtils.ParseInteger("0" + value[(i + 1)..j], 8, int.MinValue, int.MaxValue);
                        chars.Add((ushort)(sbyte)n);
                        i = j - 1;
                        break;
                    }
            }
        }

        byte[] bytes;
        switch (kind)
        {
            case "unicodeLE":
                bytes = new byte[chars.Count * 2];
                for (var i = 0; i < chars.Count; i++)
                {
                    bytes[i * 2] = (byte)chars[i];
                    bytes[(i * 2) + 1] = (byte)(chars[i] >> 8);
                }
                return bytes;
            case "unicodeBE":
                bytes = new byte[chars.Count * 2];
                for (var i = 0; i < chars.Count; i++)
                {
                    bytes[i * 2] = (byte)(chars[i] >> 8);
                    bytes[(i * 2) + 1] = (byte)chars[i];
                }
                return bytes;
            default:
                bytes = new byte[chars.Count];
                for (var i = 0; i < chars.Count; i++)
                {
                    bytes[i] = (byte)chars[i];
                }
                return bytes;
        }
    }

    /// <summary>
    /// 对应 MagicDetector.detect 返回非 octet-stream：<paramref name="data"/> 是 magic 头部（最多 64KB）。
    /// 与 Java 一样，缓冲区按「窗口 + 偏移区间」分配并以 0 补齐，正则会在补齐的 0 上继续匹配。
    /// </summary>
    public bool Matches(ReadOnlySpan<byte> data)
    {
        if (data.Length < _offsetBegin)
        {
            return false;
        }
        var avail = data[_offsetBegin..];
        if (_isRegex)
        {
            return MatchRegex(avail);
        }
        // 缓冲区读到的字节数少于模式长度时不匹配；缓冲区超出实际数据的部分是 0
        if (avail.Length < _window)
        {
            return false;
        }
        var span = _offsetEnd - _offsetBegin;
        for (var i = 0; i <= span; i++)
        {
            var match = true;
            for (var j = 0; match && j < _window; j++)
            {
                var index = i + j;
                var b = index < avail.Length ? avail[index] : (byte)0;
                var masked = (sbyte)b & (sbyte)_mask[j];
                if (_ignoreCase && masked >= 'A' && masked <= 'Z')
                {
                    masked += 'a' - 'A';
                }
                match = masked == (sbyte)_pattern[j];
            }
            if (match)
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>对应 Java 的 ISO_8859_1 解码加 <c>region(i, length+i).lookingAt()</c>：每个字节当作一个 Latin-1 字符。</summary>
    private bool MatchRegex(ReadOnlySpan<byte> avail)
    {
        var span = _offsetEnd - _offsetBegin;
        var total = _window + span;
        var chars = ArrayPool<char>.Shared.Rent(total);
        try
        {
            var n = Math.Min(total, avail.Length);
            for (var k = 0; k < n; k++)
            {
                chars[k] = (char)avail[k];
            }
            // 其余位置补 '\0'（Java 的缓冲区以 0 补齐）
            Array.Clear(chars, n, total - n);
            for (var i = 0; i <= span; i++)
            {
                if (_regex!.IsMatch(chars.AsSpan(i, _window)))
                {
                    return true;
                }
            }
            return false;
        }
        finally
        {
            ArrayPool<char>.Shared.Return(chars);
        }
    }
}
