using System.Text;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Json;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 请求体的根值、集合字段收到字符串、未知字段的超长数字，期望值取自 e2e 的 Jackson 2.21.4 实跑用例
/// （<c>test_json_root.py</c> 的 JACKSON_EXTRA、<c>test_system_oauth2_binding.py</c>）。
/// </summary>
public class JsonBodyRootTests
{
    public sealed class Sample
    {
        public string? Name { get; set; }

        public List<string?>? Names { get; set; }

        public List<string?>? Nullable { get; set; }

        public List<long>? Strict { get; set; }

        public HashSet<long?>? Boxed { get; set; }
    }

    private static Sample Read(string json) => (Sample)JsonBody.Read(typeof(Sample), Encoding.UTF8.GetBytes(json));

    private static string Message(string json) => Assert.Throws<ServiceException>(() => Read(json)).Message;

    [Theory]
    [InlineData("\"\"")]
    [InlineData("\" \" {}")]
    [InlineData("\"\\t\\n\"")]
    public void BlankStringRootHasEmptyValue(string json) => Assert.Equal("请求参数类型错误:", Message(json));

    [Theory]
    [InlineData("\"sample\"")]
    [InlineData("true {}")]
    [InlineData("7")]
    [InlineData("false]")]
    [InlineData("true,")]
    [InlineData("[]")]
    public void OtherRootsAreTypeMismatch(string json) => Assert.Equal("请求参数类型错误", Message(json));

    [Theory]
    [InlineData("null")]
    [InlineData("null{}")]
    [InlineData("null {}")]
    public void NullRootIsBodyMissing(string json) => Assert.Equal("请求参数类型错误: request body 缺失", Message(json));

    [Theory]
    [InlineData("truex")]
    [InlineData("true中")]
    [InlineData("false_")]
    [InlineData("null1")]
    [InlineData("nullé")]
    public void LiteralGluedToIdentifierIsParseError(string json) =>
        Assert.Throws<InvalidOperationException>(() => Read(json));

    [Fact]
    public void CollectionGivenBlankStringIsInvalidFormatWithEmptyValue()
    {
        Assert.Equal("请求参数类型错误:", Message("""{"names":""}"""));
        Assert.Equal("请求参数类型错误:", Message("""{"names":" "}"""));
        Assert.Equal("请求参数类型错误:", Message("""{"strict":""}"""));
    }

    [Fact]
    public void CollectionGivenOtherScalarIsMismatchedInputWithField()
    {
        Assert.Equal("请求参数类型错误:names", Message("""{"names":"https://example.com/cb"}"""));
        Assert.Equal("请求参数类型错误:names", Message("""{"names":1}"""));
        Assert.Equal("请求参数类型错误:names", Message("""{"names":{}}"""));
    }

    [Fact]
    public void ReferenceAndNullableElementsKeepNullMembers()
    {
        var sample = Read("""{"names":["a",null],"nullable":[null,"b"],"boxed":[null,"",3]}""");
        Assert.Equal(["a", null], sample.Names!);
        Assert.Equal([null, "b"], sample.Nullable!);
        Assert.Equal(new HashSet<long?> { null, 3 }, sample.Boxed!);
    }

    [Theory]
    [InlineData("""{"strict":[1,null]}""")]
    [InlineData("""{"strict":[1,""]}""")]
    public void NonNullableValueElementsRejectNullMembers(string json) =>
        Assert.Throws<InvalidOperationException>(() => Read(json));

    [Fact]
    public void OverlongNumberInUnknownMemberIsSystemError()
    {
        var digits = new string('1', 1001);
        Assert.Throws<InvalidOperationException>(() => Read($$"""{"name":"n","other":{{digits}}}"""));
        Assert.Throws<InvalidOperationException>(() => Read($$"""{"other":[1,{"deep":[{{digits}}]}]}"""));
        // 1000 位仍可以跳过
        Assert.Equal("n", Read($$"""{"name":"n","other":{{new string('1', 1000)}}}""").Name);
    }

    [Fact]
    public void EarlierBindingErrorWinsOverOverlongUnknownNumber()
    {
        var digits = new string('1', 1001);
        Assert.Equal("请求参数类型错误:names", Message($$"""{"names":"x","other":{{digits}}}"""));
    }
}
