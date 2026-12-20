using System.Globalization;
using System.Xml;

namespace Yudao.Module.Infra.File.FileType;

/// <summary>
/// 对应 Tika 的 <c>MimeTypesReader</c>：把 tika-mimetypes.xml 读入 <see cref="MimeTypes"/>。
/// Java 用非命名空间感知的 SAX 解析，按 qName 处理 mime-type、alias、sub-class-of、glob、root-XML、magic、match 等元素；
/// 这里用 <see cref="XmlReader"/> 按同样的顺序处理，嵌套的 <c>&lt;match&gt;</c> 用 <see cref="ClauseRecord"/> 栈还原为
/// AndClause、OrClause、MinShouldMatchClause。
/// </summary>
internal sealed class MimeTypesReader
{
    private readonly MimeTypes _types;
    private MimeType? _type;
    private int _priority;
    private ClauseRecord? _current;

    private MimeTypesReader(MimeTypes types)
    {
        _types = types;
    }

    /// <summary>读取一份 mimetypes XML。</summary>
    public static void Read(MimeTypes types, Stream xml)
    {
        var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Ignore, XmlResolver = null };
        using var reader = XmlReader.Create(xml, settings);
        new MimeTypesReader(types).ReadAll(reader);
    }

    private void ReadAll(XmlReader reader)
    {
        while (reader.Read())
        {
            switch (reader.NodeType)
            {
                case XmlNodeType.Element:
                    var empty = reader.IsEmptyElement;
                    var name = reader.Name;
                    StartElement(name, reader);
                    if (empty)
                    {
                        EndElement(name);
                    }
                    break;
                case XmlNodeType.EndElement:
                    EndElement(reader.Name);
                    break;
                default:
                    break;
            }
        }
    }

    private void StartElement(string name, XmlReader attrs)
    {
        if (_type is null)
        {
            if (name == "mime-type")
            {
                var typeName = attrs.GetAttribute("type") ?? throw new InvalidOperationException("filetype: mime-type 缺少 type 属性");
                var interpreted = attrs.GetAttribute("interpreted") == "true";
                var type = _types.ForNameRegister(typeName);
                _type = type;
                type.Interpreted = interpreted;
            }
            return;
        }

        switch (name)
        {
            case "alias":
                {
                    var v = attrs.GetAttribute("type") ?? throw new InvalidOperationException("filetype: alias 缺少 type 属性");
                    var alias = MediaType.Parse(v) ?? throw new InvalidOperationException("filetype: alias 非法: " + v);
                    _types.Registry.AddAlias(_type.Type, alias);
                    break;
                }
            case "sub-class-of":
                {
                    var v = attrs.GetAttribute("type") ?? throw new InvalidOperationException("filetype: sub-class-of 缺少 type 属性");
                    var parent = MediaType.Parse(v) ?? throw new InvalidOperationException("filetype: sub-class-of 非法: " + v);
                    _types.Registry.AddSuperType(_type.Type, parent);
                    break;
                }
            case "glob":
                {
                    var pattern = attrs.GetAttribute("pattern");
                    if (pattern is not null)
                    {
                        var isRegex = string.Equals(attrs.GetAttribute("isregex"), "true", StringComparison.OrdinalIgnoreCase);
                        _types.Patterns.Add(pattern, isRegex, _type);
                    }
                    break;
                }
            case "root-XML":
                _type.AddRootXml(attrs.GetAttribute("namespaceURI") ?? string.Empty, attrs.GetAttribute("localName") ?? string.Empty);
                break;
            case "match":
                StartMatch(attrs);
                break;
            case "magic":
                {
                    _priority = 50;
                    var v = attrs.GetAttribute("priority");
                    if (!string.IsNullOrEmpty(v))
                    {
                        _priority = (int)JavaStrings.ParseInteger(v, 10, int.MinValue, int.MaxValue);
                    }
                    _current = new ClauseRecord(null, null);
                    break;
                }
            default:
                break;
        }
    }

    private void StartMatch(XmlReader attrs)
    {
        var minShouldMatch = attrs.GetAttribute("minShouldMatch");
        if (minShouldMatch is not null)
        {
            var n = (int)JavaStrings.ParseInteger(minShouldMatch, 10, int.MinValue, int.MaxValue);
            _current = new ClauseRecord(_current, new MinShouldMatchValue(n));
            return;
        }
        var kind = attrs.GetAttribute("type") ?? "string";
        var offset = attrs.GetAttribute("offset");
        var value = attrs.GetAttribute("value");
        var mask = attrs.GetAttribute("mask");
        var detector = MagicDetector.Parse(kind, offset, value, mask);
        _current = new ClauseRecord(_current, new MagicMatch(_type!.Type, kind, offset, value, mask, detector));
    }

    private void EndElement(string name)
    {
        if (_type is null)
        {
            return;
        }
        switch (name)
        {
            case "mime-type":
                _type = null;
                break;
            case "match":
                Stop(_current!);
                break;
            case "magic":
                foreach (var clause in _current!.SubClauses ?? [])
                {
                    _type.AddMagic(new Magic(_type, _priority, clause));
                }
                _current = null;
                break;
            default:
                break;
        }
    }

    /// <summary>对应 ClauseRecord.stop：有子条件的 match 与子条件组成 And；子条件有多个时先组成 Or。</summary>
    private void Stop(ClauseRecord record)
    {
        if (record.Clause is MinShouldMatchValue min)
        {
            var subs = record.SubClauses;
            if (subs is null || subs.Count == 0)
            {
                throw new InvalidOperationException("filetype: clauses must be not null with size > 0");
            }
            if (min.Value > subs.Count)
            {
                throw new InvalidOperationException(
                    string.Create(CultureInfo.InvariantCulture, $"filetype: min ({min.Value}) cannot be > clauses.size ({subs.Count})"));
            }
            if (min.Value <= 0)
            {
                throw new InvalidOperationException(string.Create(CultureInfo.InvariantCulture, $"filetype: min cannot be <= 0: {min.Value}"));
            }
            record.Clause = new MinShouldMatchClause(min.Value, subs);
        }
        else if (record.SubClauses is not null)
        {
            Clause sub = record.SubClauses.Count == 1 ? record.SubClauses[0] : new OrClause(record.SubClauses);
            record.Clause = new AndClause([record.Clause!, sub]);
        }
        var parent = record.Parent ?? throw new InvalidOperationException("filetype: match 不在 magic 内");
        (parent.SubClauses ??= []).Add(record.Clause!);
        _current = parent;
    }

    /// <summary>对应 MimeTypesReader.ClauseRecord。</summary>
    private sealed class ClauseRecord
    {
        public ClauseRecord(ClauseRecord? parent, Clause? clause)
        {
            Parent = parent;
            Clause = clause;
        }

        public ClauseRecord? Parent { get; }

        public Clause? Clause { get; set; }

        public List<Clause>? SubClauses { get; set; }
    }
}
