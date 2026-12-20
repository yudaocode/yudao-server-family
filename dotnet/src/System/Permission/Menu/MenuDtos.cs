using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Permission.Menu;

/// <summary>管理后台 - 菜单创建/修改 Request VO（MenuSaveVO）。</summary>
public sealed class MenuSaveVO
{
    public long? Id { get; set; }

    [NotBlank("菜单名称不能为空")]
    [Size(0, 50, "菜单名称长度不能超过50个字符")]
    public string? Name { get; set; }

    /// <summary>Java 的 @Size(max = 100) 没写文案，取 Hibernate 中文默认文案。</summary>
    [Size(0, 100, "个数必须在0和100之间")]
    public string? Permission { get; set; }

    [NotNull("菜单类型不能为空")]
    public int? Type { get; set; }

    [NotNull("显示顺序不能为空")]
    public int? Sort { get; set; }

    [NotNull("父菜单 ID 不能为空")]
    public long? ParentId { get; set; }

    [Size(0, 200, "路由地址不能超过200个字符")]
    public string? Path { get; set; }

    public string? Icon { get; set; }

    /// <summary>Java 注解是 max = 200，文案写的是 255，照抄。</summary>
    [Size(0, 200, "组件路径不能超过255个字符")]
    public string? Component { get; set; }

    public string? ComponentName { get; set; }

    [NotNull("状态不能为空")]
    public int? Status { get; set; }

    public bool? Visible { get; set; }

    public bool? KeepAlive { get; set; }

    public bool? AlwaysShow { get; set; }
}

/// <summary>管理后台 - 菜单列表 Request VO（MenuListReqVO，接口参数不带 @Valid）。</summary>
public sealed class MenuListReqVO
{
    public string? Name { get; set; }

    public int? Status { get; set; }
}

/// <summary>管理后台 - 菜单信息 Response VO（MenuRespVO）。</summary>
public sealed class MenuRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string? Permission { get; init; }

    public int Type { get; init; }

    public int Sort { get; init; }

    public long ParentId { get; init; }

    public string? Path { get; init; }

    public string? Icon { get; init; }

    public string? Component { get; init; }

    public string? ComponentName { get; init; }

    public int Status { get; init; }

    public bool? Visible { get; init; }

    public bool? KeepAlive { get; init; }

    public bool? AlwaysShow { get; init; }

    public DateTime CreateTime { get; init; }

    internal static MenuRespVO Of(MenuDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Permission = row.Permission,
        Type = row.Type,
        Sort = row.Sort,
        ParentId = row.ParentId,
        Path = row.Path,
        Icon = row.Icon,
        Component = row.Component,
        ComponentName = row.ComponentName,
        Status = row.Status,
        Visible = row.Visible,
        KeepAlive = row.KeepAlive,
        AlwaysShow = row.AlwaysShow,
        CreateTime = row.CreateTime,
    };
}

/// <summary>管理后台 - 菜单精简信息 Response VO（MenuSimpleRespVO）。</summary>
public sealed class MenuSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public long ParentId { get; init; }

    public int Type { get; init; }

    internal static MenuSimpleRespVO Of(MenuDO row) => new() { Id = row.Id, Name = row.Name, ParentId = row.ParentId, Type = row.Type };
}
