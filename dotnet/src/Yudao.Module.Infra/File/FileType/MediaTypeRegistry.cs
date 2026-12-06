namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>MediaTypeRegistry</c>：记录别名与「子类 -> 父类」继承关系。
/// 键都是规范化后的类型字符串（含参数），与 Java 里以 MediaType 做键等价。载入完成后只读，可并发查询。
/// </summary>
internal sealed class MediaTypeRegistry
{
    // 防御继承环：Java 遇到环会栈溢出，这里按不是特化关系处理
    private const int MaxSuperTypeDepth = 256;

    private readonly Dictionary<string, MediaType> _registry = new(StringComparer.Ordinal);
    private readonly Dictionary<string, MediaType> _inheritance = new(StringComparer.Ordinal);

    /// <summary>别名（含规范类型自身）到规范类型的映射，供模型转储枚举别名。</summary>
    public IReadOnlyDictionary<string, MediaType> Registry => _registry;

    public void AddType(MediaType type)
    {
        _registry[type.ToString()] = type;
    }

    /// <summary>把 <paramref name="alias"/> 登记为 <paramref name="type"/> 的别名。</summary>
    public void AddAlias(MediaType type, MediaType alias)
    {
        _registry[alias.ToString()] = type;
    }

    public void AddSuperType(MediaType type, MediaType supertype)
    {
        _inheritance[type.ToString()] = supertype;
    }

    /// <summary>把别名换成规范类型，保留参数。</summary>
    public MediaType Normalize(MediaType type)
    {
        if (!_registry.TryGetValue(type.BaseType.ToString(), out var canonical))
        {
            return type;
        }
        return type.HasParameters ? MediaType.WithParameters(canonical, type.Parameters!) : canonical;
    }

    /// <summary>对应 isSpecializationOf(a, b)：a 是 b 的真子类型。</summary>
    public bool IsSpecializationOf(MediaType a, MediaType b)
    {
        return IsInstanceOf(GetSupertype(a), b, 0);
    }

    private bool IsInstanceOf(MediaType? a, MediaType b, int depth)
    {
        if (a is null || depth > MaxSuperTypeDepth)
        {
            return false;
        }
        return a.EqualsType(b) || IsInstanceOf(GetSupertype(a), b, depth + 1);
    }

    /// <summary>
    /// 对应 getSupertype：先查显式继承，再按参数、+xml、+zip、text/*、*empty* 的隐式规则，最后都归到 application/octet-stream。
    /// </summary>
    public MediaType? GetSupertype(MediaType type)
    {
        if (_inheritance.TryGetValue(type.ToString(), out var sup))
        {
            return sup;
        }
        if (type.HasParameters)
        {
            return type.BaseType;
        }
        var subtype = type.Subtype;
        if (subtype.EndsWith("+xml", StringComparison.Ordinal))
        {
            return MediaType.ApplicationXml;
        }
        if (subtype.EndsWith("+zip", StringComparison.Ordinal))
        {
            return MediaType.ApplicationZip;
        }
        var typeName = type.TypeName;
        if (typeName == "text" && !MediaType.TextPlain.EqualsType(type))
        {
            return MediaType.TextPlain;
        }
        if (typeName.Contains("empty", StringComparison.Ordinal) && !MediaType.Empty.EqualsType(type))
        {
            return MediaType.Empty;
        }
        if (!MediaType.OctetStream.EqualsType(type))
        {
            return MediaType.OctetStream;
        }
        return null;
    }
}
