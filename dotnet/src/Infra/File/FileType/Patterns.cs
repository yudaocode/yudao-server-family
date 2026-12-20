using System.Buffers;
using System.Text;
using System.Text.RegularExpressions;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>Patterns</c>：按文件名识别类型。匹配顺序是整名精确匹配、<c>*.ext</c> 扩展名（最长优先）、
/// 复杂 glob/正则（按长度降序）。载入完成并调用 <see cref="Finish"/> 后只读，可并发查询。
/// </summary>
internal sealed class Patterns
{
    // 用 SearchValues 而不是 char[]：常量数组初始化会让编译器生成 <PrivateImplementationDetails>（见 MagicDetector.DecodeValue 的说明）
    private static readonly SearchValues<char> GlobMeta = SearchValues.Create("*?[");

    private readonly MediaTypeRegistry _registry;
    private readonly Dictionary<string, MimeType> _names = new(StringComparer.Ordinal);
    private readonly Dictionary<string, MimeType> _extensions = new(StringComparer.Ordinal);
    private readonly Dictionary<string, GlobEntry> _globs = new(StringComparer.Ordinal);
    private List<GlobEntry> _sortedGlobs = [];

    public Patterns(MediaTypeRegistry registry)
    {
        _registry = registry;
    }

    public IReadOnlyDictionary<string, MimeType> Names => _names;

    public IReadOnlyDictionary<string, MimeType> Extensions => _extensions;

    /// <summary>对应 Java 的 TreeMap&lt;String, MimeType&gt;(LengthComparator)：键更长的在前，等长按字典序。</summary>
    public IReadOnlyList<GlobEntry> SortedGlobs => _sortedGlobs;

    public int MinExtensionLength { get; private set; } = int.MaxValue;

    public int MaxExtensionLength { get; private set; }

    /// <summary>
    /// 对应 Patterns.add：<paramref name="isJavaRegex"/> 为真时按正则登记；否则无通配符的是文件名，形如 <c>*.ext</c> 的是扩展名，
    /// 其它通配符先编译成正则。同名冲突时更具体（子类型）的覆盖父类型，无法判断时报错。
    /// </summary>
    public void Add(string pattern, bool isJavaRegex, MimeType type)
    {
        if (isJavaRegex)
        {
            AddGlob(pattern, type);
            return;
        }
        if (!pattern.AsSpan().ContainsAny(GlobMeta))
        {
            AddName(pattern, type);
            return;
        }
        if (pattern.StartsWith('*') && !pattern.AsSpan(1).ContainsAny(GlobMeta))
        {
            var ext = pattern[1..];
            AddExtension(ext, type);
            type.AddExtension(ext);
            return;
        }
        AddGlob(CompileGlob(pattern), type);
    }

    private (bool Replace, bool Ignore) Replaceable(MimeType? previous, MimeType type)
    {
        if (previous is null || _registry.IsSpecializationOf(previous.Type, type.Type))
        {
            return (true, false);
        }
        if (ReferenceEquals(previous, type) || _registry.IsSpecializationOf(type.Type, previous.Type))
        {
            return (false, true);
        }
        return (false, false);
    }

    private void AddName(string name, MimeType type)
    {
        _names.TryGetValue(name, out var previous);
        var (replace, ignore) = Replaceable(previous, type);
        if (replace)
        {
            _names[name] = type;
        }
        else if (!ignore)
        {
            throw new InvalidOperationException("filetype: Conflicting name pattern: " + name);
        }
    }

    private void AddExtension(string ext, MimeType type)
    {
        _extensions.TryGetValue(ext, out var previous);
        var (replace, ignore) = Replaceable(previous, type);
        if (replace)
        {
            _extensions[ext] = type;
            MinExtensionLength = Math.Min(MinExtensionLength, ext.Length);
            MaxExtensionLength = Math.Max(MaxExtensionLength, ext.Length);
        }
        else if (!ignore)
        {
            throw new InvalidOperationException("filetype: Conflicting extension pattern: " + ext);
        }
    }

    private void AddGlob(string glob, MimeType type)
    {
        _globs.TryGetValue(glob, out var existing);
        var (replace, ignore) = Replaceable(existing?.Type, type);
        if (replace)
        {
            if (existing is not null)
            {
                existing.Type = type;
            }
            else
            {
                _globs[glob] = new GlobEntry(glob, RegexUtils.CompileMatches(glob), type);
            }
        }
        else if (!ignore)
        {
            throw new InvalidOperationException("filetype: Conflicting glob pattern: " + glob);
        }
    }

    /// <summary>全部登记完成后固定 glob 的匹配顺序：键更长的在前，等长按字典序。</summary>
    public void Finish()
    {
        var list = _globs.Values.ToList();
        list.Sort(static (a, b) =>
        {
            var d = b.Key.Length - a.Key.Length;
            return d != 0 ? d : StringUtils.Compare(a.Key, b.Key);
        });
        _sortedGlobs = list;
    }

    /// <summary>对应 Patterns.matches：没有匹配返回 null。</summary>
    public MimeType? Matches(string name)
    {
        if (_names.TryGetValue(name, out var byName))
        {
            return byName;
        }
        var maxLen = Math.Min(MaxExtensionLength, name.Length);
        for (var n = maxLen; n >= MinExtensionLength; n--)
        {
            if (_extensions.TryGetValue(name[^n..], out var byExt))
            {
                return byExt;
            }
        }
        foreach (var entry in _sortedGlobs)
        {
            if (entry.Regex.IsMatch(name))
            {
                return entry.Type;
            }
        }
        return null;
    }

    /// <summary>
    /// 对应 Patterns.compile：通配符转 Java 正则，<c>?</c> 是任意单字符，<c>*</c> 是任意串，正则元字符转义，首尾加 <c>\A</c> <c>\z</c>。
    /// </summary>
    private static string CompileGlob(string glob)
    {
        var sb = new StringBuilder();
        sb.Append(@"\A");
        foreach (var ch in glob)
        {
            switch (ch)
            {
                case '?':
                    sb.Append('.');
                    break;
                case '*':
                    sb.Append(".*");
                    break;
                case '\\' or '[' or ']' or '^' or '.' or '-' or '$' or '+' or '(' or ')' or '{' or '}' or '|':
                    sb.Append('\\').Append(ch);
                    break;
                default:
                    sb.Append(ch);
                    break;
            }
        }
        sb.Append(@"\z");
        return sb.ToString();
    }
}

/// <summary>一条复杂 glob：<see cref="Key"/> 是 Java 正则文本（用于排序与冲突判断），<see cref="Regex"/> 是它的 .NET 等价物。</summary>
internal sealed class GlobEntry
{
    public GlobEntry(string key, Regex regex, MimeType type)
    {
        Key = key;
        Regex = regex;
        Type = type;
    }

    public string Key { get; }

    public Regex Regex { get; }

    public MimeType Type { get; set; }
}
