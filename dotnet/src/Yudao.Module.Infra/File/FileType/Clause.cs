using System.Globalization;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>对应 Tika 的 <c>Clause</c>：对文件头部字节求值的匹配条件。</summary>
internal abstract class Clause
{
    public abstract bool Eval(ReadOnlySpan<byte> data);

    public abstract int Size { get; }

    /// <summary>对应 Java 的 toString，参与 magic 排序的最后一级比较与模型转储。</summary>
    public abstract override string ToString();

    /// <summary>对应 Java List/Arrays 的 toString：<c>[a, b]</c>。</summary>
    protected static string Join(List<Clause> clauses)
    {
        return "[" + string.Join(", ", clauses.Select(c => c.ToString())) + "]";
    }
}

/// <summary>对应 Tika 的 <c>Magic</c>：某个类型的一条 magic 规则，带优先级。</summary>
internal sealed class Magic
{
    private readonly Clause _clause;

    public Magic(MimeType type, int priority, Clause clause)
    {
        Type = type;
        Priority = priority;
        _clause = clause;
        Text = "[" + priority.ToString(CultureInfo.InvariantCulture) + "/" + clause + "]";
    }

    public MimeType Type { get; }

    public int Priority { get; }

    /// <summary>对应 Magic.toString：<c>[优先级/条件]</c>。</summary>
    public string Text { get; }

    public int Size => _clause.Size;

    public bool Eval(ReadOnlySpan<byte> data)
    {
        return _clause.Eval(data);
    }

    /// <summary>对应 Magic.compareTo：优先级高的在前，其次长度大的在前，再按类型名、描述串倒序。</summary>
    public static int Compare(Magic a, Magic o)
    {
        var diff = o.Priority - a.Priority;
        if (diff == 0)
        {
            diff = o.Size - a.Size;
        }
        if (diff == 0)
        {
            diff = JavaStrings.Compare(o.Type.Name, a.Type.Name);
        }
        if (diff == 0)
        {
            diff = JavaStrings.Compare(o.Text, a.Text);
        }
        return diff;
    }
}

/// <summary>对应 Tika 的 <c>MagicMatch</c>：一条 <c>&lt;match&gt;</c>，由 <see cref="MagicDetector"/> 求值。</summary>
internal sealed class MagicMatch : Clause
{
    private readonly MediaType _mediaType;
    private readonly string _kind;
    private readonly string? _offset;
    private readonly string? _value;
    private readonly string? _mask;
    private readonly MagicDetector _detector;

    public MagicMatch(MediaType mediaType, string kind, string? offset, string? value, string? mask, MagicDetector detector)
    {
        _mediaType = mediaType;
        _kind = kind;
        _offset = offset;
        _value = value;
        _mask = mask;
        _detector = detector;
    }

    /// <summary>
    /// 对应 MagicMatch.eval：detector 命中时返回的是这条 magic 自己的类型，Java 用 <c>!= MediaType.OCTET_STREAM</c> 判断是否命中，
    /// 所以类型本身就是 application/octet-stream 的 magic（如 host16 0x1F1F）永远不会命中。
    /// </summary>
    public override bool Eval(ReadOnlySpan<byte> data)
    {
        return _detector.Matches(data) && !_mediaType.EqualsType(MediaType.OctetStream);
    }

    public override int Size => _detector.Length;

    public override string ToString()
    {
        return _mediaType + " " + _kind + " " + (_offset ?? "null") + " " + (_value ?? "null") + " " + (_mask ?? "null");
    }
}

/// <summary>对应 AndClause：全部满足。</summary>
internal sealed class AndClause : Clause
{
    private readonly List<Clause> _clauses;

    public AndClause(List<Clause> clauses)
    {
        _clauses = clauses;
    }

    public override bool Eval(ReadOnlySpan<byte> data)
    {
        foreach (var sub in _clauses)
        {
            if (!sub.Eval(data))
            {
                return false;
            }
        }
        return true;
    }

    public override int Size => _clauses.Sum(c => c.Size);

    public override string ToString()
    {
        return "and" + Join(_clauses);
    }
}

/// <summary>对应 OrClause：任一满足。</summary>
internal sealed class OrClause : Clause
{
    private readonly List<Clause> _clauses;

    public OrClause(List<Clause> clauses)
    {
        _clauses = clauses;
    }

    public override bool Eval(ReadOnlySpan<byte> data)
    {
        foreach (var sub in _clauses)
        {
            if (sub.Eval(data))
            {
                return true;
            }
        }
        return false;
    }

    public override int Size => _clauses.Max(c => c.Size);

    public override string ToString()
    {
        return "or" + Join(_clauses);
    }
}

/// <summary>对应 MinShouldMatchClause：至少 min 条满足。</summary>
internal sealed class MinShouldMatchClause : Clause
{
    private readonly int _min;
    private readonly List<Clause> _clauses;

    public MinShouldMatchClause(int min, List<Clause> clauses)
    {
        _min = min;
        _clauses = clauses;
    }

    public override bool Eval(ReadOnlySpan<byte> data)
    {
        var matches = 0;
        foreach (var sub in _clauses)
        {
            if (sub.Eval(data))
            {
                matches++;
                if (matches >= _min)
                {
                    return true;
                }
            }
        }
        return false;
    }

    public override int Size => _clauses.Max(c => c.Size);

    public override string ToString()
    {
        return "minShouldMatch (min: " + _min.ToString(CultureInfo.InvariantCulture) + ") " + Join(_clauses);
    }
}

/// <summary>对应 MimeTypesReader.MinShouldMatchVal：载入时的占位，只在 stop 时换成真正的 <see cref="MinShouldMatchClause"/>。</summary>
internal sealed class MinShouldMatchValue : Clause
{
    public MinShouldMatchValue(int value)
    {
        Value = value;
    }

    public int Value { get; }

    public override int Size => 0;

    public override bool Eval(ReadOnlySpan<byte> data)
    {
        throw new InvalidOperationException("filetype: MinShouldMatchValue 只是占位，不能求值");
    }

    public override string ToString()
    {
        return "minShouldMatch " + Value.ToString(CultureInfo.InvariantCulture);
    }
}
