using ValidationContext = System.ComponentModel.DataAnnotations.ValidationContext;
using ValidationResult = System.ComponentModel.DataAnnotations.ValidationResult;
using IValidatableObject = System.ComponentModel.DataAnnotations.IValidatableObject;
using Yudao.Framework.Common.Pojo;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Common.Validation;
using Yudao.Framework.Web.Binding;
using Yudao.Module.System.Dal;

namespace Yudao.Module.System.Tenant;

/// <summary>用户 App - 租户信息。</summary>
public sealed record AppTenantRespVO(long Id, string Name);

/// <summary>
/// 管理后台 - 租户 Response VO，字段顺序与 Java TenantRespVO 一致；登录前接口只填 id、name，其余为 null。
/// </summary>
public sealed class TenantRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public string? ContactName { get; init; }

    public string? ContactMobile { get; init; }

    public int? Status { get; init; }

    public IReadOnlyList<string>? Websites { get; init; }

    public long? PackageId { get; init; }

    public DateTime? ExpireTime { get; init; }

    public int? AccountCount { get; init; }

    public DateTime? CreateTime { get; init; }

    internal static TenantRespVO Simple(TenantDO row) => new() { Id = row.Id, Name = row.Name };

    /// <summary>BeanUtils.toBean(TenantDO, TenantRespVO)：websites 按 StringListTypeHandler 读取（列为 null 时为 null）。</summary>
    internal static TenantRespVO Of(TenantDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        ContactName = row.ContactName,
        ContactMobile = row.ContactMobile,
        Status = row.Status,
        Websites = TenantWebsites.Parse(row.Websites),
        PackageId = row.PackageId,
        ExpireTime = row.ExpireTime,
        AccountCount = row.AccountCount,
        CreateTime = row.CreateTime,
    };
}

/// <summary>管理后台 - 租户创建/修改 Request VO（TenantSaveReqVO）。属性按 Java 字段声明顺序排列。</summary>
public sealed class TenantSaveReqVO : IValidatableObject
{
    public long? Id { get; set; }

    [NotNull("租户名不能为空")]
    public string? Name { get; set; }

    [NotNull("联系人不能为空")]
    public string? ContactName { get; set; }

    public string? ContactMobile { get; set; }

    [NotNull("租户状态")]
    public int? Status { get; set; }

    /// <summary>List&lt;String&gt;：null 成员保留（StringListTypeHandler 用 CollUtil.join 写成 "null"）。</summary>
    public List<string?>? Websites { get; set; }

    [NotNull("租户套餐编号不能为空")]
    public long? PackageId { get; set; }

    [NotNull("过期时间不能为空")]
    public DateTime? ExpireTime { get; set; }

    [NotNull("账号数量不能为空")]
    public int? AccountCount { get; set; }

    [Pattern("^[a-zA-Z0-9]{4,30}$", "用户账号由 数字、字母 组成")]
    [Size(4, 30, "用户账号长度为 4-30 个字符")]
    public string? Username { get; set; }

    [Length(4, 16, "密码长度为 4-16 位")]
    public string? Password { get; set; }

    /// <summary>Java @AssertTrue isUsernameValid：修改（id 不为 null）时不需要；新增时 username、password 都不能为空（ObjectUtil.isAllNotEmpty）。</summary>
    public IEnumerable<ValidationResult> Validate(ValidationContext validationContext)
    {
        if (Id is null && (string.IsNullOrEmpty(Username) || string.IsNullOrEmpty(Password)))
        {
            yield return new ValidationResult("用户账号、密码不能为空", ["usernameValid"]);
        }
    }
}

/// <summary>管理后台 - 租户分页 Request VO（TenantPageReqVO）。</summary>
public sealed class TenantPageReqVO : PageParam
{
    public string? Name { get; set; }

    public string? ContactName { get; set; }

    public string? ContactMobile { get; set; }

    public int? Status { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>管理后台 - 租户套餐 Response VO（TenantPackageRespVO）。</summary>
public sealed class TenantPackageRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    public int Status { get; init; }

    public string? Remark { get; init; }

    /// <summary>
    /// Set&lt;Long&gt;：JacksonTypeHandler 读成 HashSet，按 Java HashSet 的顺序输出；列为空白时为 null；历史数据里的 null 成员照 Java 输出。
    /// </summary>
    public IReadOnlyList<long?>? MenuIds { get; init; }

    public DateTime CreateTime { get; init; }

    internal static TenantPackageRespVO Of(TenantPackageDO row) => new()
    {
        Id = row.Id,
        Name = row.Name,
        Status = row.Status,
        Remark = row.Remark,
        MenuIds = JsonLongSet.ParseWithNulls(row.MenuIds) is { } ids ? HashSetUtils.OrderWithNulls(ids) : null,
        CreateTime = row.CreateTime,
    };
}

/// <summary>管理后台 - 租户套餐精简 Response VO（TenantPackageSimpleRespVO）。</summary>
public sealed class TenantPackageSimpleRespVO
{
    public long Id { get; init; }

    public string Name { get; init; } = "";

    internal static TenantPackageSimpleRespVO Of(TenantPackageDO row) => new() { Id = row.Id, Name = row.Name };
}

/// <summary>管理后台 - 租户套餐创建/修改 Request VO（TenantPackageSaveReqVO）。</summary>
public sealed class TenantPackageSaveReqVO
{
    public long? Id { get; set; }

    [NotEmpty("套餐名不能为空")]
    public string? Name { get; set; }

    [NotNull("状态不能为空")]
    [InEnum("状态必须是 {value}", 0, 1)]
    public int? Status { get; set; }

    public string? Remark { get; set; }

    /// <summary>Set&lt;Long&gt;：null 成员保留，由服务按系统异常拒绝（Java 会把 null 存进 JSON 列，见差异记录）。</summary>
    [NotNull("关联的菜单编号不能为空")]
    public List<long?>? MenuIds { get; set; }
}

/// <summary>管理后台 - 租户套餐分页 Request VO（TenantPackagePageReqVO）。</summary>
public sealed class TenantPackagePageReqVO : PageParam
{
    public string? Name { get; set; }

    public int? Status { get; set; }

    public string? Remark { get; set; }

    /// <summary>创建时间范围（LocalDateTime[]，yyyy-MM-dd HH:mm:ss）。</summary>
    [DateTimeFormat(Schema = JavaSchemaPosition.AfterFormat)]
    public DateTime?[]? CreateTime { get; set; }
}

/// <summary>
/// system_tenant.websites 的读写，对应 Java StringListTypeHandler：写入时用逗号连接（CollUtil.join，null 成员写成 "null"），
/// 读取时按逗号拆分并去掉每段首尾空白（Hutool CharUtil.isBlankChar）、丢弃空段（StrUtil.splitTrim），列为 null 时为 null。
/// </summary>
internal static class TenantWebsites
{
    public static string Format(IEnumerable<string?> websites) => string.Join(',', websites.Select(website => website ?? "null"));

    public static List<string>? Parse(string? value) =>
        value is null
            ? null
            : [.. value.Split(',').Select(TrimBlank).Where(part => part.Length > 0)];

    private static string TrimBlank(string part)
    {
        var start = 0;
        var end = part.Length;
        while (start < end && StringUtils.IsBlankChar(part[start]))
        {
            start++;
        }
        while (end > start && StringUtils.IsBlankChar(part[end - 1]))
        {
            end--;
        }
        return part[start..end];
    }
}
