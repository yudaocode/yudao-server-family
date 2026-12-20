using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using IValidatableObject = System.ComponentModel.DataAnnotations.IValidatableObject;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Dict;
using Yudao.Module.System.Dal;
using Yudao.Module.System.Dept;
using Yudao.Module.System.Permission;
using Yudao.Module.System.Permission.Role;
using Yudao.Module.System.Post;

namespace Yudao.Module.System.User;

/// <summary>管理后台 - 用户创建/修改 Request VO（UserSaveReqVO）。属性按 Java 字段声明顺序排列。</summary>
public sealed class UserSaveReqVO : IValidatableObject
{
    public long? Id { get; set; }

    [NotBlank("用户账号不能为空")]
    [Pattern("^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成")]
    [Size(4, 30, "用户账号长度为 4-30 个字符")]
    public string? Username { get; set; }

    [Size(0, 30, "用户昵称长度不能超过30个字符")]
    public string? Nickname { get; set; }

    public string? Remark { get; set; }

    public long? DeptId { get; set; }

    /// <summary>Set&lt;Long&gt;：null 成员保留下来，由校验岗位时报「当前岗位不存在」（Java HashSet 里 null 排第一个）。</summary>
    public List<long?>? PostIds { get; set; }

    [Email("邮箱格式不正确")]
    [Size(0, 50, "邮箱长度不能超过 50 个字符")]
    public string? Email { get; set; }

    [Mobile]
    public string? Mobile { get; set; }

    public int? Sex { get; set; }

    public string? Avatar { get; set; }

    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }

    /// <summary>Java @AssertTrue isPasswordValid：新增（id 为 null）时密码不能为空。</summary>
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (Id is null && string.IsNullOrEmpty(Password))
        {
            yield return new ValidationResult("密码不能为空", ["passwordValid"]);
        }
    }
}

/// <summary>管理后台 - 用户更新密码 Request VO（UserUpdatePasswordReqVO）。</summary>
public sealed class UserUpdatePasswordReqVO
{
    [NotNull("用户编号不能为空")]
    public long? Id { get; set; }

    [NotEmpty("密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }
}

/// <summary>管理后台 - 用户更新状态 Request VO（UserUpdateStatusReqVO）。</summary>
public sealed class UserUpdateStatusReqVO
{
    [NotNull("角色编号不能为空")]
    public long? Id { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("修改状态必须是 {value}", 0, 1)]
    [InDict("common_status")]
    public int? Status { get; set; }
}

/// <summary>管理后台 - 用户分页 Request VO（UserPageReqVO，接口参数 @Valid）。</summary>
public sealed class UserPageReqVO : PageParam
{
    public string? Username { get; set; }

    public string? Mobile { get; set; }

    public int? Status { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    public DateTime?[]? CreateTime { get; set; }

    public long? DeptId { get; set; }

    public long? RoleId { get; set; }
}

/// <summary>管理后台 - 用户信息 Response VO（UserRespVO）。</summary>
public sealed class UserRespVO
{
    public long Id { get; init; }

    public string Username { get; init; } = "";

    public string Nickname { get; init; } = "";

    public string? Remark { get; init; }

    public long? DeptId { get; init; }

    public string? DeptName { get; init; }

    /// <summary>Set&lt;Long&gt;：按 Java HashSet 的顺序输出；列为空时为 null；历史数据里的 null 成员照 Java 输出。</summary>
    public IReadOnlyList<long?>? PostIds { get; init; }

    public string? Email { get; init; }

    public string? Mobile { get; init; }

    public int? Sex { get; init; }

    public string? Avatar { get; init; }

    public int Status { get; init; }

    public string? LoginIp { get; init; }

    public DateTime? LoginDate { get; init; }

    public DateTime CreateTime { get; init; }

    /// <summary>UserConvert#convert(user, dept)：部门存在时填部门名。</summary>
    internal static UserRespVO Of(AdminUserDO row, IReadOnlyDictionary<long, DeptDO> depts) => new()
    {
        Id = row.Id,
        Username = row.Username,
        Nickname = row.Nickname,
        Remark = row.Remark,
        DeptId = row.DeptId,
        DeptName = row.DeptId is { } deptId && depts.TryGetValue(deptId, out var dept) ? dept.Name : null,
        PostIds = PostIdsOf(row),
        Email = row.Email,
        Mobile = row.Mobile,
        Sex = row.Sex,
        Avatar = row.Avatar,
        Status = row.Status,
        LoginIp = row.LoginIp,
        LoginDate = row.LoginDate,
        CreateTime = row.CreateTime,
    };

    internal static IReadOnlyList<long?>? PostIdsOf(AdminUserDO row) =>
        JsonLongSet.ParseWithNulls(row.PostIds) is { } ids ? HashSetUtils.OrderWithNulls(ids) : null;
}

/// <summary>管理后台 - 用户精简信息 Response VO（UserSimpleRespVO）。</summary>
public sealed class UserSimpleRespVO
{
    public long Id { get; init; }

    public string Nickname { get; init; } = "";

    public string? Avatar { get; init; }

    public int? Sex { get; init; }

    public long? DeptId { get; init; }

    public string? DeptName { get; init; }

    /// <summary>UserConvert#convertSimpleList 的单个元素。</summary>
    internal static UserSimpleRespVO Of(AdminUserDO row, IReadOnlyDictionary<long, DeptDO> depts) => new()
    {
        Id = row.Id,
        Nickname = row.Nickname,
        Avatar = row.Avatar,
        Sex = row.Sex,
        DeptId = row.DeptId,
        DeptName = row.DeptId is { } deptId && depts.TryGetValue(deptId, out var dept) ? dept.Name : null,
    };
}

/// <summary>管理后台 - 用户个人中心信息 Response VO（UserProfileRespVO）。</summary>
public sealed class UserProfileRespVO
{
    public long Id { get; init; }

    public string Username { get; init; } = "";

    public string Nickname { get; init; } = "";

    public string? Email { get; init; }

    public string? Mobile { get; init; }

    public int? Sex { get; init; }

    public string? Avatar { get; init; }

    public string? LoginIp { get; init; }

    public DateTime? LoginDate { get; init; }

    public DateTime CreateTime { get; init; }

    public IReadOnlyList<RoleSimpleRespVO> Roles { get; init; } = [];

    public DeptSimpleRespVO? Dept { get; init; }

    /// <summary>用户没有岗位时为 null。</summary>
    public IReadOnlyList<PostSimpleRespVO>? Posts { get; init; }
}

/// <summary>管理后台 - 用户个人信息更新 Request VO（UserProfileUpdateReqVO）。</summary>
public sealed class UserProfileUpdateReqVO
{
    [Size(0, 30, "用户昵称长度不能超过 30 个字符")]
    public string? Nickname { get; set; }

    [Email("邮箱格式不正确")]
    [Size(0, 50, "邮箱长度不能超过 50 个字符")]
    public string? Email { get; set; }

    [Length(11, 11, "手机号长度必须 11 位")]
    public string? Mobile { get; set; }

    public int? Sex { get; set; }

    [Url("头像地址格式不正确")]
    public string? Avatar { get; set; }
}

/// <summary>管理后台 - 用户个人中心更新密码 Request VO（UserProfileUpdatePasswordReqVO）。</summary>
public sealed class UserProfileUpdatePasswordReqVO
{
    [NotEmpty("旧密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? OldPassword { get; set; }

    [NotEmpty("新密码不能为空")]
    [Length(4, 16, "密码长度为 4-16 位")]
    public string? NewPassword { get; set; }
}
