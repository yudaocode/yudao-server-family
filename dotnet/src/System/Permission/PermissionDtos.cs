using Yudao.Framework.Common.Validation;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.Permission;

/// <summary>
/// 管理后台 - 赋予角色菜单 Request VO（PermissionAssignRoleMenuReqVO）。menuIds 缺省为空集合；显式 null 时 Java 在 removeIf 上
/// NPE；null 成员在按租户菜单 removeIf 时去掉。
/// </summary>
public sealed class PermissionAssignRoleMenuReqVO
{
    [NotNull("角色编号不能为空")]
    public long? RoleId { get; set; }

    public List<long?>? MenuIds { get; set; } = [];
}

/// <summary>
/// 管理后台 - 赋予角色数据权限 Request VO（PermissionAssignRoleDataScopeReqVO）。dataScopeDeptIds 缺省为空集合；显式 null 时
/// updateById 跳过该列。
/// </summary>
public sealed class PermissionAssignRoleDataScopeReqVO
{
    [NotNull("角色编号不能为空")]
    public long? RoleId { get; set; }

    [NotNull("数据范围不能为空")]
    // 类里有同名属性 DataScope，枚举写全命名空间
    [InEnum("数据范围必须是 {value}", Enums.DataScope.All, Enums.DataScope.DeptCustom, Enums.DataScope.DeptOnly,
        Enums.DataScope.DeptAndChild, Enums.DataScope.Self)]
    public int? DataScope { get; set; }

    public List<long?>? DataScopeDeptIds { get; set; } = [];
}

/// <summary>
/// 管理后台 - 赋予用户角色 Request VO（PermissionAssignUserRoleReqVO）。roleIds 缺省为空集合；显式 null 时 CollUtil.subtract
/// 按空集合处理（删除全部角色）。
/// </summary>
public sealed class PermissionAssignUserRoleReqVO
{
    [NotNull("用户编号不能为空")]
    public long? UserId { get; set; }

    public List<long?>? RoleIds { get; set; } = [];
}
