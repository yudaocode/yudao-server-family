namespace Yudao.Module.Infra.File.FileType;

/// <summary>对应 Tika 的 <c>MimeType</c>：一个媒体类型及其 magic、root-XML、扩展名。载入完成后只读。</summary>
internal sealed class MimeType
{
    private readonly List<string> _extensions = [];

    public MimeType(MediaType type)
    {
        Type = type;
    }

    public MediaType Type { get; }

    public List<Magic> Magics { get; } = [];

    public List<RootXml> RootXmls { get; } = [];

    public IReadOnlyList<string> Extensions => _extensions;

    /// <summary>对应 MimeType.interpreted：服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信。</summary>
    public bool Interpreted { get; set; }

    public string Name => Type.ToString();

    /// <summary>对应 MimeType.addExtension：保持登记顺序，重复的不再加入。</summary>
    public void AddExtension(string extension)
    {
        if (!_extensions.Contains(extension, StringComparer.Ordinal))
        {
            _extensions.Add(extension);
        }
    }

    /// <summary>对应 MimeType.getExtension：第一个登记的扩展名（含点），没有则空串。</summary>
    public string GetExtension()
    {
        return _extensions.Count == 0 ? string.Empty : _extensions[0];
    }

    public void AddRootXml(string namespaceUri, string localName)
    {
        if (namespaceUri.Length == 0 && localName.Length == 0)
        {
            throw new InvalidOperationException("filetype: Both namespaceURI and localName cannot be empty");
        }
        RootXmls.Add(new RootXml(namespaceUri, localName));
    }

    /// <summary>对应 MimeType.matchesXML：空的命名空间与空串等价，本地名要求完全相等。</summary>
    public bool MatchesXml(string namespaceUri, string localName)
    {
        foreach (var x in RootXmls)
        {
            if (x.Matches(namespaceUri, localName))
            {
                return true;
            }
        }
        return false;
    }

    public void AddMagic(Magic magic)
    {
        Magics.Add(magic);
    }
}

/// <summary>对应 MimeType.RootXML：按根元素的命名空间与本地名匹配 XML 类型。</summary>
internal sealed record RootXml(string NamespaceUri, string LocalName)
{
    public bool Matches(string namespaceUri, string localName)
    {
        if (NamespaceUri.Length != 0)
        {
            if (!string.Equals(NamespaceUri, namespaceUri, StringComparison.Ordinal))
            {
                return false;
            }
        }
        else if (namespaceUri.Length != 0)
        {
            return false;
        }
        if (LocalName.Length != 0)
        {
            return string.Equals(LocalName, localName, StringComparison.Ordinal);
        }
        return localName.Length == 0;
    }
}
