using System.Text;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 盒装（int?、long?、bool?）与基本类型（int、long、bool）对空串、"null" 字符串和字面 null 的区别，
/// 按 Jackson 2.21.4 默认：盒装得到 null；基本类型得到 0 / false。
/// </summary>
public class JavaJsonBodyBoxedTests
{
    public sealed class Sample
    {
        public int? BoxedInt { get; set; } = -1;

        public long? BoxedLong { get; set; } = -1;

        public bool? BoxedBool { get; set; } = true;

        public int PrimitiveInt { get; set; } = -1;

        public long PrimitiveLong { get; set; } = -1;

        public bool PrimitiveBool { get; set; } = true;

        public List<long>? Ids { get; set; }
    }

    private static Sample Read(string json) => (Sample)JavaJsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes(json));

    [Theory]
    [InlineData("\"\"")]
    [InlineData("\"  \"")]
    [InlineData("\"null\"")]
    [InlineData("null")]
    public void BoxedValuesBecomeNull(string value)
    {
        var sample = Read($$"""{"boxedInt":{{value}},"boxedLong":{{value}},"boxedBool":{{value}}}""");

        Assert.Null(sample.BoxedInt);
        Assert.Null(sample.BoxedLong);
        Assert.Null(sample.BoxedBool);
    }

    [Theory]
    [InlineData("\"\"")]
    [InlineData("\"null\"")]
    [InlineData("null")]
    public void PrimitiveValuesBecomeDefault(string value)
    {
        var sample = Read($$"""{"primitiveInt":{{value}},"primitiveLong":{{value}},"primitiveBool":{{value}}}""");

        Assert.Equal(0, sample.PrimitiveInt);
        Assert.Equal(0L, sample.PrimitiveLong);
        Assert.False(sample.PrimitiveBool);
    }

    [Fact]
    public void BoxedValuesStillConvertNormalSamples()
    {
        var sample = Read("""{"boxedInt":" 12 ","boxedLong":"9007199254740993","boxedBool":"TRUE"}""");
        Assert.Equal(12, sample.BoxedInt);
        Assert.Equal(9007199254740993L, sample.BoxedLong);
        Assert.True(sample.BoxedBool);

        sample = Read("""{"boxedInt":7.9,"boxedLong":-3,"boxedBool":0}""");
        Assert.Equal(7, sample.BoxedInt);
        Assert.Equal(-3L, sample.BoxedLong);
        Assert.False(sample.BoxedBool);
    }

    [Fact]
    public void BoxedValuesKeepTypeMismatchMessages()
    {
        var error = Assert.Throws<ServiceException>(() => Read("""{"boxedInt":"abc"}"""));
        Assert.Equal((400, "请求参数类型错误:abc"), (error.Code, error.Message));
        error = Assert.Throws<ServiceException>(() => Read("""{"boxedBool":"yes"}"""));
        Assert.Equal((400, "请求参数类型错误:yes"), (error.Code, error.Message));
        error = Assert.Throws<ServiceException>(() => Read("""{"boxedLong":true}"""));
        Assert.Equal((400, "请求参数类型错误:boxedLong"), (error.Code, error.Message));
    }

    [Fact]
    public void CollectionMemberEmptyStringIsRejectedNotZero()
    {
        // List<Long> 的空串成员在 Java 里是 null 成员；.NET 不保存 null 成员（dotnet/AGENTS.md「与 Java 的差异」），按系统异常拒绝，
        // 不能悄悄存成 0
        Assert.Throws<InvalidOperationException>(() => Read("""{"ids":[1,""]}"""));
        Assert.Equal([1L, 2L], Read("""{"ids":[1,"2"]}""").Ids);
    }
}
