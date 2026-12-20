namespace Yudao.Module.System.Enums;

/// <summary>
/// 数据范围，对应 Java DataScopeEnum。
/// </summary>
public static class DataScope
{
    /// <summary>全部数据权限。</summary>
    public const int All = 1;

    /// <summary>指定部门数据权限。</summary>
    public const int DeptCustom = 2;

    /// <summary>部门数据权限。</summary>
    public const int DeptOnly = 3;

    /// <summary>部门及以下数据权限。</summary>
    public const int DeptAndChild = 4;

    /// <summary>仅本人数据权限。</summary>
    public const int Self = 5;

    /// <summary>全部取值（@InEnum(DataScopeEnum.class)）。</summary>
    public static readonly int[] Values = [All, DeptCustom, DeptOnly, DeptAndChild, Self];
}
