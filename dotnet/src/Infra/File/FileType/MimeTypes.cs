using System.Reflection;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>MimeTypes</c>（在只有 tika-core、没有额外 Detector 服务时，DefaultDetector 等价于它）：
/// 先按 magic 与 XML 根元素识别，再把文件名当线索细分。载入完成后只读，可并发使用。
/// </summary>
internal sealed class MimeTypes
{
    private const string ResourceName = "Yudao.Module.Infra.File.FileType.tika-mimetypes.xml";

    /// <summary>对应 MimeTypes.getMinLength()：magic 与 XML 根元素只看文件头部 64KB。</summary>
    private const int MagicHeaderLength = 64 * 1024;

    private static readonly Lazy<MimeTypes> DefaultInstance =
        new(() => Load(OpenEmbeddedXml()), LazyThreadSafetyMode.ExecutionAndPublication);

    private readonly Dictionary<string, MimeType> _types = new(StringComparer.Ordinal);
    private List<Magic> _magics = [];
    private List<MimeType> _xmls = [];

    private MimeTypes()
    {
        Registry = new MediaTypeRegistry();
        Patterns = new Patterns(Registry);
        RootMimeType = new MimeType(MediaType.OctetStream);
        TextMimeType = new MimeType(MediaType.TextPlain);
        HtmlMimeType = new MimeType(MediaType.TextHtml);
        XmlMimeType = new MimeType(MediaType.ApplicationXml);
        Add(RootMimeType);
        Add(TextMimeType);
        Add(XmlMimeType);
    }

    /// <summary>对应 MimeTypes.getDefaultMimeTypes()：首次调用时解析内嵌的 tika-mimetypes.xml，之后复用；解析失败时每次都抛同一个异常。</summary>
    public static MimeTypes Default => DefaultInstance.Value;

    public MediaTypeRegistry Registry { get; }

    public Patterns Patterns { get; }

    public MimeType RootMimeType { get; }

    public MimeType TextMimeType { get; }

    public MimeType HtmlMimeType { get; }

    public MimeType XmlMimeType { get; }

    /// <summary>全部已登记类型，键是规范化后的名字。</summary>
    public IReadOnlyDictionary<string, MimeType> Types => _types;

    /// <summary>init 之后按优先级排好序的全部 magic。</summary>
    public IReadOnlyList<Magic> Magics => _magics;

    /// <summary>init 之后按名字排序、带 root-XML 的类型。</summary>
    public IReadOnlyList<MimeType> Xmls => _xmls;

    private static Stream OpenEmbeddedXml()
    {
        return typeof(MimeTypes).Assembly.GetManifestResourceStream(ResourceName)
            ?? throw new InvalidOperationException("filetype: 缺少内嵌资源 " + ResourceName);
    }

    /// <summary>对应 MimeTypesFactory.create：读取 XML 后调用 init 固定 magic 与 root-XML 的顺序。</summary>
    internal static MimeTypes Load(Stream xml)
    {
        using (xml)
        {
            var mimeTypes = new MimeTypes();
            MimeTypesReader.Read(mimeTypes, xml);
            mimeTypes.Init();
            return mimeTypes;
        }
    }

    private void Add(MimeType type)
    {
        Registry.AddType(type.Type);
        _types[type.Type.ToString()] = type;
    }

    /// <summary>对应 MimeTypes.forName 载入 XML 时的用法：按规范化后的名字查找，没有则新建并登记。</summary>
    internal MimeType ForNameRegister(string name)
    {
        var type = MediaType.Parse(name) ?? throw new InvalidOperationException("filetype: Invalid media type name: " + name);
        var normalised = Registry.Normalize(type);
        if (_types.TryGetValue(normalised.ToString(), out var existing))
        {
            return existing;
        }
        var created = new MimeType(type);
        Add(created);
        return created;
    }

    /// <summary>
    /// 对应 MimeTypes.forName 的查询语义，但不登记新类型（Java 会把未知类型登记进全局表，
    /// 这里是并发读，登记只会让表无限增长，且不影响任何识别结果）。格式非法时返回 null（Java 抛 MimeTypeException）。
    /// </summary>
    public MimeType? ForName(string? name)
    {
        var type = MediaType.Parse(name);
        if (type is null)
        {
            return null;
        }
        return _types.TryGetValue(Registry.Normalize(type).ToString(), out var existing) ? existing : new MimeType(type);
    }

    /// <summary>对应 MimeTypes.init：汇总所有类型的 magic 与 root-XML，并排序。</summary>
    private void Init()
    {
        var names = _types.Keys.ToList();
        names.Sort(StringComparer.Ordinal);
        var magics = new List<Magic>();
        var xmls = new List<MimeType>();
        foreach (var name in names)
        {
            var type = _types[name];
            magics.AddRange(type.Magics);
            if (type.RootXmls.Count > 0)
            {
                xmls.Add(type);
            }
        }
        // 稳定排序：Java 的 Collections.sort 是稳定的归并排序
        _magics = magics.OrderBy(m => m, Comparer<Magic>.Create(Magic.Compare)).ToList();
        _xmls = xmls.OrderBy(x => x.Name, StringComparer.Ordinal).ToList();
        Patterns.Finish();
    }

    /// <summary>对应 MimeTypes.getMimeType(String)：先按原名，再按小写名，都不匹配则为 octet-stream。</summary>
    public MimeType GetMimeTypeByName(string name)
    {
        return Patterns.Matches(name) ?? Patterns.Matches(StringUtils.ToLowerEnglish(name)) ?? RootMimeType;
    }

    /// <summary>
    /// 对应 MimeTypes.getMimeType(byte[])：按 magic 优先级匹配，XML 与 HTML 再按根元素细分，
    /// 没有任何 magic 命中时按文本统计兜底。data 最多 64KB。
    /// </summary>
    private List<MimeType> GetMimeTypes(ReadOnlySpan<byte> data)
    {
        if (data.Length == 0)
        {
            return [RootMimeType];
        }

        var result = new List<MimeType>();
        var currentPriority = -1;
        foreach (var magic in _magics)
        {
            if (currentPriority > 0 && currentPriority > magic.Priority)
            {
                break;
            }
            if (magic.Eval(data))
            {
                result.Add(magic.Type);
                currentPriority = magic.Priority;
            }
        }

        if (result.Count > 0)
        {
            for (var i = 0; i < result.Count; i++)
            {
                var name = result[i].Name;
                if (name != "application/xml" && name != "text/html")
                {
                    continue;
                }
                if (XmlRootExtractor.TryExtract(data, out var root))
                {
                    foreach (var xml in _xmls)
                    {
                        if (xml.MatchesXml(root.NamespaceUri, root.LocalName))
                        {
                            result[i] = xml;
                            break;
                        }
                    }
                }
                else if (name == "application/xml")
                {
                    // XML 的 magic 优先级高于 HTML：走到这里可能是不合法 XML 的 HTML（TIKA-2419），先单独试 HTML 的 magic，
                    // 否则判为格式不正确的 XML，降为 text/plain
                    result[i] = MatchesHtmlMagic(data) ? HtmlMimeType : TextMimeType;
                }
            }
            return result;
        }

        return [TextDetector.IsText(data, MagicHeaderLength) ? TextMimeType : RootMimeType];
    }

    private bool MatchesHtmlMagic(ReadOnlySpan<byte> data)
    {
        foreach (var magic in _magics)
        {
            if (magic.Type.Type.EqualsType(HtmlMimeType.Type) && magic.Eval(data))
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>
    /// 对应 MimeTypes.applyHint：线索类型与某个候选相同或是其子类型时，用线索替换；否则保持候选。
    /// </summary>
    private List<MimeType> ApplyHint(List<MimeType> possible, MimeType hint)
    {
        if (possible.Count == 0)
        {
            return [hint];
        }
        foreach (var type in possible)
        {
            if (hint.Type.EqualsType(type.Type) || Registry.IsSpecializationOf(hint.Type, type.Type))
            {
                return [hint];
            }
        }
        return possible;
    }

    /// <summary>
    /// 对应 Tika.detect(byte[], name) 经 CompositeDetector 到 MimeTypes.detect 的全过程：
    /// 读取头部 64KB 做 magic 匹配，再把文件名当线索细分。<paramref name="resourceName"/> 为 null 表示不带文件名。
    /// </summary>
    public MediaType Detect(ReadOnlySpan<byte> data, string? resourceName)
    {
        if (data.Length > MagicHeaderLength)
        {
            data = data[..MagicHeaderLength];
        }
        var possible = GetMimeTypes(data);

        if (resourceName is not null)
        {
            var (name, isHttp, hasName) = ResourceNameForHint(resourceName);
            if (hasName)
            {
                var hint = GetMimeTypeByName(name);
                // 服务端脚本（php、jsp 等）的扩展名在 http(s) 地址里不可信
                if (!(isHttp && hint.Interpreted))
                {
                    possible = ApplyHint(possible, hint);
                }
            }
        }

        var detected = possible.Count == 0 ? MediaType.OctetStream : possible[0].Type;
        // CompositeDetector：只有比 octet-stream 更具体的结果才采用
        return Registry.IsSpecializationOf(detected, MediaType.OctetStream) ? detected : MediaType.OctetStream;
    }

    /// <summary>
    /// 对应 MimeTypes.detect 里从 resourceName 取文件名的步骤：先当 URI 解析，取解码后 path 的最后一段；
    /// 不合法的 URI 直接用原字符串。
    /// </summary>
    private static (string Name, bool IsHttp, bool HasName) ResourceNameForHint(string resourceName)
    {
        if (!UriUtils.TryParse(resourceName, out var uri))
        {
            return (resourceName, false, true);
        }
        var isHttp = uri.Scheme is not null && uri.Scheme.StartsWith("http", StringComparison.Ordinal);
        if (uri.Path is null)
        {
            return (string.Empty, isHttp, false);
        }
        var slash = uri.Path.LastIndexOf('/');
        if (slash + 1 < uri.Path.Length)
        {
            return (uri.Path[(slash + 1)..], isHttp, true);
        }
        return (string.Empty, isHttp, false);
    }
}
