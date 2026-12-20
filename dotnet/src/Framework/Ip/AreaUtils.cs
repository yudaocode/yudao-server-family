using System.Globalization;

namespace Yudao.Framework.Ip;

/// <summary>
/// 一个地区节点（Java <c>Area</c>）。<see cref="Children"/> 按 area.csv 的行序。
/// </summary>
public sealed class Area
{
    internal Area(int id, string name, int type)
    {
        Id = id;
        Name = name;
        Type = type;
    }

    /// <summary>全球（<c>Area.ID_GLOBAL</c>）。</summary>
    public const int IdGlobal = 0;

    /// <summary>中国（<c>Area.ID_CHINA</c>）。</summary>
    public const int IdChina = 1;

    public int Id { get; }

    public string Name { get; }

    /// <summary>地区类型（<c>AreaTypeEnum</c>：1 国家、2 省份、3 城市、4 地区；全球为 0）。</summary>
    public int Type { get; }

    public Area? Parent { get; private set; }

    public IReadOnlyList<Area> Children => _children;

    private readonly List<Area> _children = [];

    internal void Attach(Area parent)
    {
        Parent = parent;
        parent._children.Add(this);
    }
}

/// <summary>
/// Java <c>AreaUtils</c>：area.csv（原样取自 Java 基线的 resources，内嵌进程序集，见同目录 NOTICE）在第一次使用时加载。
/// </summary>
public static class AreaUtils
{
    /// <summary><c>AreaTypeEnum</c> 的取值个数（国家、省份、城市、地区），<see cref="Format"/> 用它防止死循环。</summary>
    private const int AreaTypeCount = 4;

    private static readonly Lazy<Dictionary<int, Area>> Areas = new(Load);

    private static Dictionary<int, Area> Load()
    {
        using var stream = typeof(AreaUtils).Assembly.GetManifestResourceStream("Yudao.Framework.Ip.area.csv")
            ?? throw new InvalidOperationException("缺少嵌入资源 area.csv");
        using var reader = new StreamReader(stream);
        var areas = new Dictionary<int, Area> { [Area.IdGlobal] = new Area(Area.IdGlobal, "全球", 0) };
        var links = new List<(int Id, int Parent)>();
        reader.ReadLine(); // 第一行是表头
        while (reader.ReadLine() is { } line)
        {
            if (line.Length == 0)
            {
                continue;
            }
            var fields = line.Split(',');
            var id = ParseId(fields[0]);
            areas[id] = new Area(id, fields[1], ParseId(fields[2]));
            links.Add((id, ParseId(fields[3])));
        }
        // 第二遍按行序建立父子关系（Java 同样先登记全部节点，再按行序挂到父节点下）
        foreach (var (id, parentId) in links)
        {
            var area = areas[id];
            if (!areas.TryGetValue(parentId, out var parent) || ReferenceEquals(area, parent))
            {
                throw new InvalidOperationException($"area.csv：{id} 的父节点 {parentId} 不合法");
            }
            area.Attach(parent);
        }
        return areas;
    }

    private static int ParseId(string text) =>
        int.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value)
            ? value
            : throw new InvalidOperationException("area.csv 的编号不是整数：" + text);

    /// <summary>地区总数（含「全球」）。</summary>
    internal static int Count => Areas.Value.Count;

    /// <summary><c>AreaUtils#getArea</c>：不存在为 null。</summary>
    public static Area? GetArea(int id) => Areas.Value.GetValueOrDefault(id);

    /// <summary>
    /// <c>AreaUtils#format(id)</c>：自下而上用空格连接名称，父节点是全球或中国时停止，最多 4 级；地区不存在时为 null。
    /// </summary>
    public static string? Format(int id)
    {
        var area = GetArea(id);
        if (area is null)
        {
            return null;
        }
        var names = new List<string>();
        for (var i = 0; i < AreaTypeCount; i++)
        {
            names.Insert(0, area.Name);
            area = area.Parent;
            if (area is null || area.Id is Area.IdGlobal or Area.IdChina)
            {
                break;
            }
        }
        return string.Join(' ', names);
    }
}
