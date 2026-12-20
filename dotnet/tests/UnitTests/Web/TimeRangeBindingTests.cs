using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 查询对象的 <c>LocalDateTime[]</c>（<c>@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")</c>）绑定。期望值来自 Spring 6.2.19
/// WebDataBinder + DefaultFormattingConversionService 的实测（参数按 ServletRequestParameterPropertyValues 的形态：
/// 参数名排序，单值为 String、多值为 String[]），探针在本轮输出目录 spring-probe/DateArrayProbe.java。
/// </summary>
public class TimeRangeBindingTests
{
    private const string A = "2026-01-01 00:00:00";
    private const string B = "2026-01-02 00:00:00";
    private const string C = "2026-01-03 00:00:00";

    private static readonly DateTime DayA = new(2026, 1, 1);
    private static readonly DateTime DayB = new(2026, 1, 2);
    private static readonly DateTime DayC = new(2026, 1, 3);

    private static DateTime?[] R(DateTime? first, DateTime? second) => [first, second];

    /// <summary>探针 VO 的字段只有 <c>@DateTimeFormat</c>。</summary>
    private const string ProbeAnnotations = DateTimeFormatAttribute.FormatAnnotation + " ";

    private static DateTime?[]? Bind(string[] plain, params (string Key, string Value)[] indexed) =>
        QueryObjectBinder.BindTimeRange("createTime", plain, indexed.Select(pair => new KeyValuePair<string, string?>(pair.Key, pair.Value)), ProbeAnnotations);

    /// <summary>带重复下标参数的绑定：<paramref name="indexed"/> 按出现顺序，同名的只把第一个值交给元素、全部值进 repeated。</summary>
    private static DateOnly?[]? BindDates(string annotations, params (string Key, string Value)[] indexed)
    {
        var first = indexed.GroupBy(pair => pair.Key).Select(group => new KeyValuePair<string, string?>(group.Key, group.First().Value)).ToList();
        var repeated = indexed.GroupBy(pair => pair.Key).Where(group => group.Count() > 1)
            .ToDictionary(group => group.Key, group => (IReadOnlyList<string>)group.Select(pair => pair.Value).ToList());
        return QueryObjectBinder.BindDateRange("visitDate", [], first, annotations, repeated);
    }

    private static string Invalid(Func<DateTime?[]?> bind) => Assert.Throws<ServiceException>(() => bind()).Message;

    private const string WholePrefix = "请求参数不正确:Failed to convert property value of type ";

    [Fact]
    public void AbsentIsNull()
    {
        Assert.Null(Bind([]));
        Assert.Null(Bind([], ("createTime[]", A)));
    }

    [Fact]
    public void ValidThirdItemKeepsFirstTwo()
    {
        Assert.Equal(R(DayA, DayB), Bind([A, B, C]));
        Assert.Equal(R(DayA, DayB), Bind([$"{A},{B},{C}"]));
        Assert.Equal(R(DayA, DayB), Bind([], ("createTime[0]", A), ("createTime[1]", B), ("createTime[2]", C)));
    }

    [Fact]
    public void RepeatedWithInvalidThirdReportsFirstFallbackFailure()
    {
        Assert.Equal(WholePrefix + "'java.lang.String[]' to required type 'java.time.LocalDateTime[]' for property 'createTime'; "
                     + $"Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [{A}]",
            Invalid(() => Bind([A, B, "bad"])));
    }

    [Fact]
    public void CommaSeparatedWithInvalidThirdReportsWholeString()
    {
        Assert.Equal(WholePrefix + "'java.lang.String' to required type 'java.time.LocalDateTime[]' for property 'createTime'; "
                     + $"Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [{A},{B},bad]",
            Invalid(() => Bind([$"{A},{B},bad"])));
        Assert.Equal(WholePrefix + "'java.lang.String' to required type 'java.time.LocalDateTime[]' for property 'createTime'; "
                     + "Failed to convert from type [java.lang.String] to type [java.time.LocalDateTime] for value [bad]",
            Invalid(() => Bind(["bad"])));
    }

    [Fact]
    public void IndexedInvalidReportsIndexedProperty()
    {
        Assert.Equal(WholePrefix + "'java.lang.String' to required type 'java.time.LocalDateTime' for property 'createTime[2]'; "
                     + "Failed to convert from type [java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat java.time.LocalDateTime] for value [bad]",
            Invalid(() => Bind([], ("createTime[0]", A), ("createTime[1]", B), ("createTime[2]", "bad"))));
        // 参数名按字符串排序：createTime[10] 先于 createTime[2]
        Assert.Contains("for property 'createTime[10]'", Invalid(() => Bind([], ("createTime[2]", "bad2"), ("createTime[10]", "bad10"))), StringComparison.Ordinal);
    }

    [Fact]
    public void CommaItemsAreTrimmedButOtherFormsAreNot()
    {
        Assert.Equal(R(DayA, DayB), Bind([$"{A} , {B}"]));
        Assert.Contains($"for value [ {A}]", Invalid(() => Bind([" " + A, B])), StringComparison.Ordinal);
        Assert.Contains($"for property 'createTime[0]'", Invalid(() => Bind([], ("createTime[0]", " " + A))), StringComparison.Ordinal);
    }

    [Fact]
    public void BlankItemsAreNull()
    {
        Assert.Equal(R(null, DayB), Bind(["", B]));
        Assert.Equal(R(null, DayB), Bind([], ("createTime[0]", ""), ("createTime[1]", B)));
    }

    [Fact]
    public void IsoFallbackIsAccepted()
    {
        Assert.Equal(R(DayA, null), Bind(["2026-01-01T00:00"]));
    }

    [Fact]
    public void IndexedAutoGrowsAndOverridesPlain()
    {
        Assert.Equal(R(null, null), Bind([], ("createTime[2]", C)));
        Assert.Equal(R(null, null), Bind([], ("createTime[255]", A)));
        Assert.Equal(R(DayA, DayC), Bind([$"{A},{B}"], ("createTime[1]", C)));
        Assert.Equal(R(DayC, null), Bind([], ("createTime['0']", C)));
    }

    [Theory]
    [InlineData("createTime[256]")]
    [InlineData("createTime[-1]")]
    [InlineData("createTime[x]")]
    public void InvalidIndexIsSystemError(string key)
    {
        Assert.Throws<InvalidOperationException>(() => Bind([], (key, A)));
    }

    /// <summary>
    /// 下标不小于 256 时 BeanWrapper 先转换该项（Java 9be291b8 双库实跑，e2e test_index_beyond_auto_grow_limit）：不合法是参数错误，合法或空串
    /// 才是越界的系统异常；负下标、非整数下标先于转换报系统异常。
    /// </summary>
    [Fact]
    public void ConversionPrecedesGrowLimitButNotIndexParsing()
    {
        Assert.Contains("for property 'createTime[300]'", Invalid(() => Bind([], ("createTime[300]", "bad"))), StringComparison.Ordinal);
        Assert.Throws<InvalidOperationException>(() => Bind([], ("createTime[256]", "")));
        Assert.Throws<InvalidOperationException>(() => Bind([], ("createTime[-1]", "bad")));
        Assert.Throws<InvalidOperationException>(() => Bind([], ("createTime[x]", "bad")));
    }

    private const string SchemaFirst = DateTimeFormatAttribute.SchemaAnnotation + " " + DateTimeFormatAttribute.FormatAnnotation + " ";

    /// <summary>
    /// 33144e8 评审实证的 Spring 6.2.19 MockMvc 探针（output/astra-four/checklist/java/all.log，字段按 pageReqVO.vm 先 @Schema 后 @DateTimeFormat）：
    /// 重复的下标按 String[] 只转换第一个值，U+00A0 不是空白，U+3000、制表符与普通空格是空白。
    /// </summary>
    [Fact]
    public void RepeatedIndexAndJavaWhitespaceMatchSpring()
    {
        const string Prefix = "请求参数不正确:Failed to convert property value of type ";
        const string Target = "to required type 'java.time.LocalDate' for property 'visitDate[0]'; Failed to convert from type [java.lang.String] to type "
                              + "[@io.swagger.v3.oas.annotations.media.Schema @org.springframework.format.annotation.DateTimeFormat java.time.LocalDate]";
        Assert.Equal(Prefix + "'java.lang.String' " + Target + " for value [\u00a0]",
            Assert.Throws<ServiceException>(() => BindDates(SchemaFirst, ("visitDate[0]", "\u00a0"))).Message);
        Assert.Equal(Prefix + "'java.lang.String[]' " + Target + " for value [\u00a0]",
            Assert.Throws<ServiceException>(() => BindDates(SchemaFirst, ("visitDate[0]", "\u00a0"), ("visitDate[0]", "2000-01-03"))).Message);
        Assert.Equal(Prefix + "'java.lang.String' " + Target + " for value [bad]",
            Assert.Throws<ServiceException>(() => BindDates(SchemaFirst, ("visitDate[0]", "bad"))).Message);
        Assert.Equal(Prefix + "'java.lang.String[]' " + Target + " for value [bad]",
            Assert.Throws<ServiceException>(() => BindDates(SchemaFirst, ("visitDate[0]", "bad"), ("visitDate[0]", "2000-01-03"))).Message);
        var day = new DateOnly(2000, 1, 3);
        Assert.Equal([day, null], BindDates(SchemaFirst, ("visitDate[0]", "2000-01-03"), ("visitDate[0]", "bad")));
        Assert.Equal([new DateOnly(2000, 1, 2), null], BindDates(SchemaFirst, ("visitDate[0]", "2000-01-02"), ("visitDate[0]", "2000-01-03")));
        foreach (var blank in new[] { "\u3000", "\t", " ", "" })
        {
            Assert.Equal([null, null], BindDates(SchemaFirst, ("visitDate[0]", blank)));
            Assert.Equal([null, null], BindDates(SchemaFirst, ("visitDate[0]", blank), ("visitDate[0]", "2000-01-03")));
        }
        Assert.Equal([null, new DateOnly(2000, 1, 2)], BindDates(SchemaFirst, ("visitDate[1]", "2000-01-02")));
    }

    /// <summary>整体设置时空白项同样按 Character.isWhitespace：U+00A0 按格式错误，逗号拆开的项按 String#trim 去掉不大于 U+0020 的字符。</summary>
    [Fact]
    public void WholeArrayBlankFollowsJavaWhitespace()
    {
        Assert.Equal(R(null, DayB), Bind(["\u3000", B]));
        Assert.Contains("for value [\u00a0]", Invalid(() => Bind(["\u00a0", B])), StringComparison.Ordinal);
        // 单个 String 的回退把整串作一项（同 CommaSeparatedWithInvalidThirdReportsWholeString）
        Assert.Contains($"for value [\u00a0,{B}]", Invalid(() => Bind([$"\u00a0,{B}"])), StringComparison.Ordinal);
    }
}
