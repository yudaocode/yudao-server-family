namespace Yudao.Framework.Common.Enums;

/// <summary>
/// 用户类型，对应 Java UserTypeEnum。
/// </summary>
public static class UserType
{
    /// <summary>会员（面向 C 端，普通用户）。</summary>
    public const int Member = 1;

    /// <summary>管理员（面向 B 端，管理后台）。</summary>
    public const int Admin = 2;
}
