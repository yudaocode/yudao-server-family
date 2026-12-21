using Xunit;
using Yudao.Framework.Excel;

namespace Yudao.UnitTests.Excel;

/// <summary>字典来源的测试替身：按字典类型给列表，并记录读了几次。</summary>
internal sealed class FakeDictSource(Dictionary<string, DictDataItem[]> data) : IDictDataSource
{
    public List<string> Calls { get; } = [];

    public Task<IReadOnlyList<DictDataItem>> GetDictDataListAsync(string dictType, CancellationToken cancellationToken = default)
    {
        Calls.Add(dictType);
        IReadOnlyList<DictDataItem> list = data.TryGetValue(dictType, out var items) ? items : [];
        return Task.FromResult(list);
    }

    public static FakeDictSource Standard() => new(new Dictionary<string, DictDataItem[]>
    {
        // 与 Go TestDicts 同一份：第一条同值（或同标签）的生效，停用项也在内
        ["status"] = [new DictDataItem("0", "开启"), new DictDataItem("1", "关闭"), new DictDataItem("1", "重复")],
        ["bool"] = [new DictDataItem("true", "是"), new DictDataItem("x", "非整数")],
        ["sex"] = [new DictDataItem("1", "男"), new DictDataItem("2", "女")],
    });
}

/// <summary>字典转换：对应 Java <c>DictFrameworkUtils#parseDictDataLabel</c>、<c>parseDictDataValue</c> 与 <c>DictConvert</c>。</summary>
public class DictConverterTests
{
    [Fact]
    public async Task ParseLabelTakesTheFirstDataWithTheSameValueAndEmptyWhenMissing()
    {
        var converter = new DictConverter(FakeDictSource.Standard());
        await converter.PreloadAsync(["status", "bool"], TestContext.Current.CancellationToken);
        Assert.Equal("开启", converter.ParseLabel("status", "0"));
        Assert.Equal("关闭", converter.ParseLabel("status", "1"));
        Assert.Equal("", converter.ParseLabel("status", "9"));
        Assert.Equal("是", converter.ParseLabel("bool", "true"));
        Assert.Equal("", converter.ParseLabel("bool", "True"));
    }

    [Fact]
    public async Task EachDictTypeIsReadOnceAndUnknownTypesAreEmpty()
    {
        var source = FakeDictSource.Standard();
        var converter = new DictConverter(source);
        await converter.PreloadAsync(["status", "status", "nothing"], TestContext.Current.CancellationToken);
        await converter.PreloadAsync(["status"], TestContext.Current.CancellationToken);
        _ = await converter.ParseValueAsync("status", "开启", TestContext.Current.CancellationToken);
        string[] expected = ["status", "nothing"];
        Assert.Equal(expected, source.Calls);
        Assert.Equal("", converter.ParseLabel("nothing", "1"));
    }

    [Fact]
    public void ParseLabelBeforePreloadIsAProgrammingError()
    {
        var converter = new DictConverter(FakeDictSource.Standard());
        Assert.Throws<InvalidOperationException>(() => converter.ParseLabel("status", "0"));
    }

    [Fact]
    public async Task ParseValueTakesTheFirstDataWithTheSameLabelAndNullWhenMissing()
    {
        var converter = new DictConverter(FakeDictSource.Standard());
        Assert.Equal("1", await converter.ParseValueAsync("status", "关闭", TestContext.Current.CancellationToken));
        Assert.Equal("1", await converter.ParseValueAsync("status", "重复", TestContext.Current.CancellationToken));
        Assert.Null(await converter.ParseValueAsync("status", "无", TestContext.Current.CancellationToken));
    }

    [Fact]
    public async Task ParseIntConvertsTheValueAndRejectsNonIntegers()
    {
        var converter = new DictConverter(FakeDictSource.Standard());
        Assert.Equal(1, await converter.ParseIntAsync("status", "重复", TestContext.Current.CancellationToken));
        Assert.Null(await converter.ParseIntAsync("status", "无", TestContext.Current.CancellationToken));
        Assert.Null(await converter.ParseIntAsync("status", null, TestContext.Current.CancellationToken));
        await Assert.ThrowsAsync<ExcelException>(() => converter.ParseIntAsync("bool", "非整数", TestContext.Current.CancellationToken));
    }
}
