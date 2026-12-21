using Yudao.Framework.Common.Enums;
using Yudao.Framework.Excel;
using Yudao.Module.System.Enums;

namespace Yudao.Module.System.User;

public sealed class UserImportExcelVO
{
    public string? Username { get; set; }

    public string? Nickname { get; set; }

    public long? DeptId { get; set; }

    public string? Email { get; set; }

    public string? Mobile { get; set; }

    public int? Sex { get; set; }

    public int? Status { get; set; }
}

public sealed class UserImportRespVO
{
    public required List<string> CreateUsernames { get; init; }

    public required List<string> UpdateUsernames { get; init; }

    /// <summary>用户名 → 失败原因；同名后写的覆盖原因，位置不变（Java LinkedHashMap）。</summary>
    public required Dictionary<string, string> FailureUsernames { get; init; }
}

/// <summary>
/// 用户导出（UserRespVO 的 <c>@ExcelProperty</c>）、导入模板与导入读取（UserImportExcelVO）的列定义。
/// </summary>
internal static class UserExcel
{
    internal const string ExportFileName = "用户数据.xls";

    internal const string ExportSheetName = "数据";

    internal const string TemplateFileName = "用户导入模板.xls";

    internal const string TemplateSheetName = "用户列表";

    internal static readonly IReadOnlyList<ExcelColumn<UserRespVO>> ExportColumns =
    [
        ExcelColumn.LongText<UserRespVO>("用户编号", row => row.Id),
        ExcelColumn.Text<UserRespVO>("用户名称", row => row.Username),
        ExcelColumn.Text<UserRespVO>("用户昵称", row => row.Nickname),
        ExcelColumn.Text<UserRespVO>("部门名称", row => row.DeptName),
        ExcelColumn.Text<UserRespVO>("用户邮箱", row => row.Email),
        ExcelColumn.Text<UserRespVO>("手机号码", row => row.Mobile),
        ExcelColumn.Dict<UserRespVO>("用户性别", DictTypeConstants.UserSex, row => row.Sex),
        ExcelColumn.Dict<UserRespVO>("帐号状态", DictTypeConstants.CommonStatus, row => row.Status),
        ExcelColumn.Text<UserRespVO>("最后登录IP", row => row.LoginIp),
        ExcelColumn.DateTime<UserRespVO>("最后登录时间", row => row.LoginDate),
    ];

    internal static readonly IReadOnlyList<ExcelColumn<UserImportExcelVO>> TemplateColumns =
    [
        ExcelColumn.Text<UserImportExcelVO>("登录名称", row => row.Username),
        ExcelColumn.Text<UserImportExcelVO>("用户名称", row => row.Nickname),
        ExcelColumn.LongText<UserImportExcelVO>("部门编号", row => row.DeptId),
        ExcelColumn.Text<UserImportExcelVO>("用户邮箱", row => row.Email),
        ExcelColumn.Text<UserImportExcelVO>("手机号码", row => row.Mobile),
        ExcelColumn.Dict<UserImportExcelVO>("用户性别", DictTypeConstants.UserSex, row => row.Sex),
        ExcelColumn.Dict<UserImportExcelVO>("账号状态", DictTypeConstants.CommonStatus, row => row.Status),
    ];

    /// <summary>UserController#importTemplate 手工造的两行示例。</summary>
    internal static IReadOnlyList<UserImportExcelVO> TemplateRows() =>
    [
        new()
        {
            Username = "yunai", DeptId = 1, Email = "yunai@iocoder.cn", Mobile = "15601691300", Nickname = "芋道",
            Status = CommonStatus.Enable, Sex = Sex.Male,
        },
        new()
        {
            Username = "yuanma", DeptId = 2, Email = "yuanma@iocoder.cn", Mobile = "15601701300", Nickname = "源码",
            Status = CommonStatus.Disable, Sex = Sex.Female,
        },
    ];

    /// <summary>
    /// 按表头文字取列（<c>@ExcelProperty</c>）转成导入行：字符串列取文本（数值单元格按 BigDecimal#toPlainString），部门编号按 Long
    /// （无法转换时整体失败），性别、状态按字典标签反解（只认文本单元格，找不到为 null，不报错）。
    /// </summary>
    internal static async Task<IReadOnlyList<UserImportExcelVO>> ReadAsync(
        IReadOnlyList<ExcelRow> rows, DictConverter dicts, CancellationToken cancellationToken = default)
    {
        var list = new List<UserImportExcelVO>(rows.Count);
        foreach (var row in rows)
        {
            list.Add(new UserImportExcelVO
            {
                Username = row.GetString("登录名称"),
                Nickname = row.GetString("用户名称"),
                DeptId = row.GetLong("部门编号"),
                Email = row.GetString("用户邮箱"),
                Mobile = row.GetString("手机号码"),
                Sex = await dicts.ParseIntAsync(DictTypeConstants.UserSex, row.GetText("用户性别"), cancellationToken).ConfigureAwait(false),
                Status = await dicts.ParseIntAsync(DictTypeConstants.CommonStatus, row.GetText("账号状态"), cancellationToken).ConfigureAwait(false),
            });
        }
        return list;
    }
}
