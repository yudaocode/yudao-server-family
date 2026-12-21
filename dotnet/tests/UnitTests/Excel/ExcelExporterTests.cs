using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.Excel;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Excel;

/// <summary>列定义、字典转换、导出入口与下载响应。</summary>
public class ExcelExporterTests
{
    private sealed record UserRow(
        long? Id, string? Name, int? Sex, string? Status, bool? Visible, DateTime? LoginDate, JsonValue? Params, long? ProcessUserId);

    private static readonly IReadOnlyList<ExcelColumn<UserRow>> Columns =
    [
        ExcelColumn.LongText<UserRow>("用户编号", row => row.Id),
        ExcelColumn.Text<UserRow>("用户名称", row => row.Name),
        ExcelColumn.Dict<UserRow>("用户性别", "sex", row => row.Sex),
        ExcelColumn.DictText<UserRow>("帐号状态", "status", row => row.Status),
        ExcelColumn.DictBool<UserRow>("是否可见", "bool", row => row.Visible),
        ExcelColumn.DateTime<UserRow>("最后登录时间", row => row.LoginDate),
        ExcelColumn.Json<UserRow>("参数", row => row.Params),
        ExcelColumn.Number<UserRow>("处理用户编号", row => row.ProcessUserId),
    ];

    private static ExcelExporter Exporter(FakeDictSource? source = null) =>
        new(new DictConverter(source ?? FakeDictSource.Standard()));

    [Fact]
    public async Task ExportsTypedCellsAndDictLabels()
    {
        var rows = new List<UserRow>
        {
            new(9007199254740993, "yunai", 1, "1", true, new DateTime(2024, 2, 29, 12, 34, 56), null, 7),
            // 字典值找不到标签写空串，字段为 null 不写单元格
            new(2, null, 9, "9", null, null, null, null),
        };
        var content = await Exporter().BuildAsync("数据", Columns, rows, TestContext.Current.CancellationToken);
        var book = new TestWorkbook(content);

        string[] headers = ["用户编号", "用户名称", "用户性别", "帐号状态", "是否可见", "最后登录时间", "参数", "处理用户编号"];
        Assert.Equal(headers, book.Header);
        var first = book.Data[0];
        Assert.Equal(new TestCell("s", "9007199254740993", 0), first[0]);
        Assert.Equal(new TestCell("s", "yunai", 0), first[1]);
        Assert.Equal(new TestCell("s", "男", 0), first[2]);
        Assert.Equal(new TestCell("s", "关闭", 0), first[3]);
        Assert.Equal(new TestCell("s", "是", 0), first[4]);
        Assert.Equal("d", first[5]!.Kind);
        Assert.Equal(45351.52425925926, first[5]!.Number);
        Assert.Null(first[6]);
        Assert.Equal("n", first[7]!.Kind);
        Assert.Equal(7.0, first[7]!.Number);

        var second = book.Data[1];
        Assert.Equal(new TestCell("s", "2", 0), second[0]);
        Assert.Null(second[1]);
        Assert.Equal(new TestCell("s", "", 0), second[2]);
        Assert.Equal(new TestCell("s", "", 0), second[3]);
        Assert.Equal(4, second.Count);
        Assert.All(book.Rows, row => Assert.True(row.Count <= headers.Length));
    }

    [Fact]
    public async Task PreloadsEachDictTypeOnceAndNoRowsStillWritesTheHeader()
    {
        var source = FakeDictSource.Standard();
        var content = await Exporter(source).BuildAsync("数据", Columns, [], TestContext.Current.CancellationToken);
        string[] types = ["sex", "status", "bool"];
        Assert.Equal(types, source.Calls);
        var book = new TestWorkbook(content);
        Assert.Equal(8, book.Header.Count);
        Assert.Empty(book.Data);
    }

    [Fact]
    public async Task JsonColumnWritesTheYudaoObjectMapperText()
    {
        var json = JsonValue.ParseFirst("{\"name\":\"芋艿\",\"n\":1}");
        ExcelColumn<UserRow>[] columns = [ExcelColumn.Json<UserRow>("参数", row => row.Params)];
        UserRow[] rows = [new(1, null, null, null, null, null, json, null)];
        var content = await Exporter().BuildAsync("数据", columns, rows, TestContext.Current.CancellationToken);
        Assert.Equal(new TestCell("s", "{\"name\":\"芋艿\",\"n\":1}", 0), new TestWorkbook(content).Data[0][0]);
    }

    [Fact]
    public async Task DownloadWritesTheJavaResponseHeadersAndTheFile()
    {
        var context = new DefaultHttpContext();
        context.Response.Body = new MemoryStream();
        UserRow[] rows = [new(1, "a", 1, "0", false, null, null, null)];
        var result = Exporter().Download("API 访问日志.xls", "数据", Columns, rows);
        await result.ExecuteResultAsync(new ActionContext(context, new RouteData(), new Microsoft.AspNetCore.Mvc.Abstractions.ActionDescriptor()));

        Assert.Equal(StatusCodes.Status200OK, context.Response.StatusCode);
        Assert.Equal("attachment;filename=API+%E8%AE%BF%E9%97%AE%E6%97%A5%E5%BF%97.xls", context.Response.Headers["Content-Disposition"].ToString());
        Assert.Equal("application/vnd.ms-excel;charset=UTF-8", context.Response.Headers["Content-Type"].ToString());
        var body = ((MemoryStream)context.Response.Body).ToArray();
        Assert.Equal((long)body.Length, context.Response.ContentLength);
        Assert.Equal("数据", new TestWorkbook(body).Sheet);
    }

    [Fact]
    public async Task HeadRequestWritesHeadersWithoutBuildingTheFile()
    {
        var context = new DefaultHttpContext();
        context.Request.Method = HttpMethods.Head;
        context.Response.Body = new MemoryStream();
        var built = false;
        var result = ExcelResults.Download("用户数据.xls", _ =>
        {
            built = true;
            return Task.FromResult(Array.Empty<byte>());
        });
        await result.ExecuteResultAsync(new ActionContext(context, new RouteData(), new Microsoft.AspNetCore.Mvc.Abstractions.ActionDescriptor()));

        Assert.False(built);
        Assert.Equal(0L, context.Response.Body.Length);
        Assert.Equal("attachment;filename=%E7%94%A8%E6%88%B7%E6%95%B0%E6%8D%AE.xls", context.Response.Headers["Content-Disposition"].ToString());
        Assert.Equal(ExcelResults.ContentType, context.Response.Headers["Content-Type"].ToString());
    }

    [Fact]
    public async Task BuildFailureHappensBeforeAnyHeaderIsWritten()
    {
        var context = new DefaultHttpContext();
        context.Response.Body = new MemoryStream();
        ExcelColumn<UserRow>[] columns = [ExcelColumn.Text<UserRow>("内容", row => row.Name)];
        UserRow[] rows = [new(1, new string('a', 40000), null, null, null, null, null, null)];
        var result = Exporter().Download("x.xls", "数据", columns, rows);
        await Assert.ThrowsAsync<ExcelException>(
            () => result.ExecuteResultAsync(new ActionContext(context, new RouteData(), new Microsoft.AspNetCore.Mvc.Abstractions.ActionDescriptor())));
        Assert.False(context.Response.Headers.ContainsKey("Content-Disposition"));
        Assert.False(context.Response.HasStarted);
    }

    [Fact]
    public void AddExcelRegistersScopedConverterAndExporter()
    {
        var services = new ServiceCollection();
        services.AddSingleton<IDictDataSource>(FakeDictSource.Standard());
        services.AddExcel();
        using var provider = services.BuildServiceProvider(validateScopes: true);
        using var scope = provider.CreateScope();
        Assert.NotNull(scope.ServiceProvider.GetRequiredService<ExcelExporter>());
        Assert.Same(scope.ServiceProvider.GetRequiredService<DictConverter>(), scope.ServiceProvider.GetRequiredService<DictConverter>());
    }
}
