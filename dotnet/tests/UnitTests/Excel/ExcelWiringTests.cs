using Xunit;
using Yudao.Framework.Excel;
using Yudao.Framework.Web.Json;
using Yudao.Module.Infra.Config;
using Yudao.Module.Infra.Job;
using Yudao.Module.Infra.Logger;
using Yudao.Module.System.Dict;
using Yudao.Module.System.Logger;
using Yudao.Module.System.Permission.Role;
using Yudao.Module.System.Post;
using Yudao.Module.System.Sms;
using Yudao.Module.System.Tenant;
using Yudao.Module.System.User;

namespace Yudao.UnitTests.Excel;

/// <summary>System、Infra 各导出接口的列定义（表头文字与顺序、单元格类型、字典转换）与用户导入、模板的行解析。</summary>
public class ExcelWiringTests
{
    private static FakeDictSource Dicts() => new(new Dictionary<string, DictDataItem[]>
    {
        ["common_status"] = [new DictDataItem("0", "开启"), new DictDataItem("1", "关闭")],
        ["system_user_sex"] = [new DictDataItem("1", "男"), new DictDataItem("2", "女")],
        ["user_type"] = [new DictDataItem("1", "会员"), new DictDataItem("2", "管理员")],
        ["infra_api_error_log_process_status"] = [new DictDataItem("0", "未处理"), new DictDataItem("1", "已处理")],
        ["infra_boolean_string"] = [new DictDataItem("true", "是"), new DictDataItem("false", "否")],
        ["infra_config_type"] = [new DictDataItem("1", "系统内置")],
        ["system_sms_template_type"] = [new DictDataItem("1", "验证码"), new DictDataItem("3", "通知")],
        ["system_sms_channel_code"] = [new DictDataItem("DEBUG_DING_TALK", "调试(钉钉)")],
    });

    private static async Task<TestWorkbook> BuildAsync<T>(IReadOnlyList<ExcelColumn<T>> columns, params T[] rows)
    {
        var exporter = new ExcelExporter(new DictConverter(Dicts()));
        return new TestWorkbook(await exporter.BuildAsync("数据", columns, rows, TestContext.Current.CancellationToken));
    }

    [Fact]
    public async Task HeadersFollowTheJavaExcelPropertyOrder()
    {
        AssertList((await BuildAsync(UserExcel.ExportColumns)).Header,
            "用户编号", "用户名称", "用户昵称", "部门名称", "用户邮箱", "手机号码", "用户性别", "帐号状态", "最后登录IP", "最后登录时间");
        AssertList((await BuildAsync(TenantExcel.Columns)).Header, "租户编号", "租户名", "联系人", "联系手机", "状态", "创建时间");
        AssertList((await BuildAsync(LoginLogExcel.Columns)).Header, "日志主键", "日志类型", "用户账号", "登录结果", "登录 IP", "浏览器 UA", "登录时间");
        AssertList((await BuildAsync(OperateLogExcel.Columns)).Header, "日志编号", "操作人", "用户类型", "操作模块类型", "操作名", "操作模块业务编号");
        AssertList((await BuildAsync(PostExcel.Columns)).Header, "岗位序号", "岗位名称", "岗位编码", "岗位排序", "状态");
        AssertList((await BuildAsync(RoleExcel.Columns)).Header, "角色序号", "角色名称", "角色标志", "角色排序", "角色状态", "数据范围");
        AssertList((await BuildAsync(DictTypeExcel.Columns)).Header, "字典主键", "字典名称", "字典类型", "状态");
        AssertList((await BuildAsync(DictDataExcel.Columns)).Header, "字典编码", "字典排序", "字典标签", "字典键值", "字典类型", "状态");
        AssertList((await BuildAsync(JobExcel.Columns)).Header,
            "任务编号", "任务名称", "任务状态", "处理器的名字", "处理器的参数", "CRON 表达式", "监控超时时间", "创建时间");
    }

    private static void AssertList(IReadOnlyList<string> actual, params string[] expected) =>
        Assert.Equal(expected, actual.ToArray());

    [Fact]
    public void ColumnCountsMatchTheRoundtripE2eExpectations()
    {
        Assert.Equal(11, SmsTemplateExcel.Columns.Count);
        Assert.Equal(23, SmsLogExcel.Columns.Count);
        Assert.Equal(9, ConfigExcel.Columns.Count);
        Assert.Equal(8, JobExcel.Columns.Count);
        Assert.Equal(11, JobLogExcel.Columns.Count);
        Assert.Equal(19, ApiAccessLogExcel.Columns.Count);
        Assert.Equal(23, ApiErrorLogExcel.Columns.Count);
        Assert.Equal(7, UserExcel.TemplateColumns.Count);
    }

    [Fact]
    public async Task UserRowUsesTextForLongAndDictLabelsAndDateForLoginDate()
    {
        var book = await BuildAsync(UserExcel.ExportColumns,
            new UserRespVO
            {
                Id = 1,
                Username = "admin",
                Nickname = "芋道",
                DeptName = "研发部",
                Email = "a@b.cn",
                Mobile = "15601691300",
                Sex = 1,
                Status = 0,
                LoginIp = "127.0.0.1",
                LoginDate = new DateTime(2024, 2, 29, 12, 34, 56),
            },
            new UserRespVO { Id = 2, Username = "u2", Nickname = "n", Sex = 9, Status = 1 });
        Assert.Equal(new TestCell("s", "1", 0), book.Data[0][0]);
        Assert.Equal(new TestCell("s", "男", 0), book.Data[0][6]);
        Assert.Equal(new TestCell("s", "开启", 0), book.Data[0][7]);
        Assert.Equal("d", book.Data[0][9]!.Kind);
        Assert.Equal(45351.52425925926, book.Data[0][9]!.Number);
        // 字典找不到标签写空串，null 字段没有单元格
        Assert.Equal(new TestCell("s", "", 0), book.Data[1][6]);
        Assert.Equal(new TestCell("s", "关闭", 0), book.Data[1][7]);
        Assert.Equal(8, book.Data[1].Count);
    }

    [Fact]
    public async Task OperateLogWritesTheUserTypeAsANumberBecauseJavaHasNoConverterThere()
    {
        var book = await BuildAsync(OperateLogExcel.Columns,
            new OperateLogRespVO { Id = 5, UserName = "管理员", UserType = 2, Type = "SYSTEM 用户", SubType = "创建用户", BizId = 7 });
        Assert.Equal(new TestCell("s", "管理员", 0), book.Data[0][1]);
        Assert.Equal("n", book.Data[0][2]!.Kind);
        Assert.Equal(2.0, book.Data[0][2]!.Number);
        Assert.Equal(new TestCell("s", "7", 0), book.Data[0][5]);
    }

    [Fact]
    public async Task ApiErrorLogProcessUserIdAndLineNumberAreNumbers()
    {
        var book = await BuildAsync(ApiErrorLogExcel.Columns,
            new ApiErrorLogRespVO
            {
                Id = 3,
                UserId = 9,
                UserType = 2,
                ExceptionTime = new DateTime(2024, 1, 2, 3, 4, 5),
                ExceptionLineNumber = 12,
                ProcessStatus = 1,
                ProcessUserId = 7,
            });
        var row = book.Data[0];
        Assert.Equal(new TestCell("s", "9", 0), row[2]);
        Assert.Equal(new TestCell("s", "管理员", 0), row[3]);
        Assert.Equal("d", row[10]!.Kind);
        Assert.Equal("n", row[18]!.Kind);
        Assert.Equal(12.0, row[18]!.Number);
        Assert.Equal(new TestCell("s", "已处理", 0), row[19]);
        Assert.Null(row[20]);
        Assert.Equal("n", row[21]!.Kind);
        Assert.Equal(7.0, row[21]!.Number);
    }

    [Fact]
    public async Task ConfigVisibleBooleanIsLookedUpByItsStringValue()
    {
        var book = await BuildAsync(ConfigExcel.Columns,
            new ConfigRespVO { Id = 1, Category = "c", Name = "n", Key = "k", Value = "v", Type = 1, Visible = false, CreateTime = new DateTime(2024, 1, 2, 3, 4, 5) });
        Assert.Equal(new TestCell("s", "系统内置", 0), book.Data[0][5]);
        Assert.Equal(new TestCell("s", "否", 0), book.Data[0][6]);
        Assert.Null(book.Data[0][7]);
        Assert.Equal("d", book.Data[0][8]!.Kind);
    }

    [Fact]
    public async Task SmsLogParamsAreJsonTextAndChannelCodeHasNoDictionary()
    {
        var book = await BuildAsync(SmsLogExcel.Columns,
            new SmsLogRespVO
            {
                Id = 1,
                ChannelId = 2,
                ChannelCode = "DEBUG_DING_TALK",
                TemplateId = 3,
                TemplateCode = "c",
                TemplateType = 3,
                TemplateContent = "x",
                TemplateParams = JsonValue.ParseFirst("{\"name\":\"芋艿\",\"n\":1}"),
                Mobile = "15601691300",
                UserId = null,
                UserType = null,
            });
        var row = book.Data[0];
        Assert.Equal(new TestCell("s", "DEBUG_DING_TALK", 0), row[2]);
        Assert.Equal(new TestCell("s", "通知", 0), row[5]);
        Assert.Equal(new TestCell("s", "{\"name\":\"芋艿\",\"n\":1}", 0), row[7]);
        Assert.Null(row[10]);
        Assert.Null(row[11]);
    }

    [Fact]
    public async Task SmsTemplateChannelCodeUsesTheChannelCodeDictionary()
    {
        var book = await BuildAsync(SmsTemplateExcel.Columns,
            new SmsTemplateRespVO { Id = 1, Type = 3, Status = 0, Code = "c", Name = "n", Content = "x", ApiTemplateId = "a", ChannelId = 2, ChannelCode = "DEBUG_DING_TALK" });
        Assert.Equal(new TestCell("s", "通知", 0), book.Data[0][1]);
        Assert.Equal(new TestCell("s", "开启", 0), book.Data[0][2]);
        Assert.Equal(new TestCell("s", "调试(钉钉)", 0), book.Data[0][9]);
    }

    [Fact]
    public async Task ImportTemplateWritesTheDeptIdAsTextAndDictLabelsForSexAndStatus()
    {
        var book = await BuildAsync(UserExcel.TemplateColumns, [.. UserExcel.TemplateRows()]);
        AssertList(book.Header, "登录名称", "用户名称", "部门编号", "用户邮箱", "手机号码", "用户性别", "账号状态");
        AssertList(book.Data[0].Select(cell => cell!.Text).ToList(), "yunai", "芋道", "1", "yunai@iocoder.cn", "15601691300", "男", "开启");
        AssertList(book.Data[1].Select(cell => cell!.Text).ToList(), "yuanma", "源码", "2", "yuanma@iocoder.cn", "15601701300", "女", "关闭");
        Assert.All(book.Data[0], cell => Assert.Equal("s", cell!.Kind));
    }

    [Fact]
    public async Task ImportRowsAreMatchedByHeaderTrimmedAndDictLabelsAreReversed()
    {
        var header = XlsxBuilder.Row(1,
            XlsxBuilder.Inline("A1", "登录名称"), XlsxBuilder.Inline("B1", "用户名称"), XlsxBuilder.Inline("C1", "部门编号"),
            XlsxBuilder.Inline("D1", "用户邮箱"), XlsxBuilder.Inline("E1", "手机号码"), XlsxBuilder.Inline("F1", "用户性别"),
            XlsxBuilder.Inline("G1", "账号状态"));
        var first = XlsxBuilder.Row(2,
            XlsxBuilder.Inline("A2", "  yunai "), XlsxBuilder.Inline("B2", "芋道"), "<c r=\"C2\"><v>1</v></c>", XlsxBuilder.Inline("D2", "a@b.cn"),
            "<c r=\"E2\"><v>1.5601691300E10</v></c>", XlsxBuilder.Inline("F2", "男"), XlsxBuilder.Inline("G2", "关闭"));
        // 部门编号文本按 Long 解析；字典找不到标签为 null；字典列只认文本单元格（数值单元格为 null）；全空行跳过
        var second = XlsxBuilder.Row(3,
            XlsxBuilder.Inline("A3", "u2"), XlsxBuilder.Inline("C3", "7"), XlsxBuilder.Inline("F3", "无此标签"), "<c r=\"G3\"><v>0</v></c>");
        var blank = XlsxBuilder.Row(4, XlsxBuilder.Inline("A4", "  "));
        var content = XlsxBuilder.Build(null, XlsxBuilder.Rows(header, first, second, blank));

        var users = await UserExcel.ReadAsync(XlsxReader.Read(content), new DictConverter(Dicts()), TestContext.Current.CancellationToken);

        Assert.Equal(2, users.Count);
        Assert.Equal("yunai", users[0].Username);
        Assert.Equal("芋道", users[0].Nickname);
        Assert.Equal(1L, users[0].DeptId);
        Assert.Equal("a@b.cn", users[0].Email);
        Assert.Equal("15601691300", users[0].Mobile);
        Assert.Equal(1, users[0].Sex);
        Assert.Equal(1, users[0].Status);
        Assert.Equal("u2", users[1].Username);
        Assert.Null(users[1].Nickname);
        Assert.Equal(7L, users[1].DeptId);
        Assert.Null(users[1].Sex);
        Assert.Null(users[1].Status);
    }

    [Fact]
    public async Task ImportReadsCsvWithDictLabelsAndQuotedText()
    {
        // 「CSV UTF-8」带 BOM；引号内的逗号、引号、换行保留
        var content = System.Text.Encoding.UTF8.GetBytes("\uFEFF登录名称,用户名称,部门编号,用户邮箱,手机号码,用户性别,账号状态\r\n"
            + "u1,新用户,100.0,u1@b.cn,15601690009,男,关闭\r\n\"u2\",\"a \"\"b\"\", c\nd\",,,,,\r\n");

        var users = await UserExcel.ReadAsync(XlsxReader.Read(content), new DictConverter(Dicts()), TestContext.Current.CancellationToken);

        Assert.Equal(2, users.Count);
        Assert.Equal(("u1", "新用户", 100L, "u1@b.cn", "15601690009", 1, 1),
            (users[0].Username, users[0].Nickname, users[0].DeptId, users[0].Email, users[0].Mobile, users[0].Sex, users[0].Status));
        Assert.Equal(("u2", "a \"b\", c\nd", null, null), (users[1].Username, users[1].Nickname, users[1].DeptId, users[1].Sex));
    }

    [Fact]
    public async Task ImportDeptIdThatIsNotANumberFailsTheWholeFile()
    {
        var header = XlsxBuilder.Row(1, XlsxBuilder.Inline("A1", "登录名称"), XlsxBuilder.Inline("B1", "部门编号"));
        var data = XlsxBuilder.Row(2, XlsxBuilder.Inline("A2", "u1"), XlsxBuilder.Inline("B2", "abc"));
        var content = XlsxBuilder.Build(null, XlsxBuilder.Rows(header, data));
        await Assert.ThrowsAsync<ExcelException>(
            () => UserExcel.ReadAsync(XlsxReader.Read(content), new DictConverter(Dicts()), TestContext.Current.CancellationToken));
    }

    [Fact]
    public async Task ImportWithOnlyAHeaderYieldsAnEmptyList()
    {
        var header = XlsxBuilder.Row(1, XlsxBuilder.Inline("A1", "登录名称"));
        var content = XlsxBuilder.Build(null, XlsxBuilder.Rows(header));
        var users = await UserExcel.ReadAsync(XlsxReader.Read(content), new DictConverter(Dicts()), TestContext.Current.CancellationToken);
        Assert.Empty(users);
    }
}
