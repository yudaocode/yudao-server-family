using Yudao.Framework.Ip;

namespace Yudao.Module.System.Ip;

public sealed class AreaNodeRespVO
{
    public int Id { get; init; }

    public string Name { get; init; } = "";

    /// <summary>叶子节点为空数组。</summary>
    public List<AreaNodeRespVO> Children { get; init; } = [];

    public static List<AreaNodeRespVO> Of(IReadOnlyList<Area> areas) =>
        [.. areas.Select(area => new AreaNodeRespVO { Id = area.Id, Name = area.Name, Children = Of(area.Children) })];
}
