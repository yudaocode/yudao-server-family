using System.Text;
using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Binding;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 表单体算不算 Servlet 参数：multipart 任意方法；urlencoded 在 POST（Tomcat parseBodyMethods）与 PUT、PATCH、DELETE
/// （FormContentFilter）；GET、HEAD、OPTIONS 的 urlencoded 体不算；JSON 体不算。查询串的值在前。
/// 超出 ASP.NET Core 表单上限（1024 个键）时读取抛 InvalidDataException，接口按系统异常处理（dotnet/AGENTS.md 第 13 节）。
/// </summary>
public class FormBodyTests
{
    private static readonly string[] QueryThenForm = ["1", "2"];

    private static readonly string[] DecodedName = ["名"];

    private static DefaultHttpContext Context(string method, string? contentType, string query = "", string body = "")
    {
        var context = new DefaultHttpContext();
        context.Request.Method = method;
        context.Request.QueryString = new QueryString(query);
        context.Request.ContentType = contentType;
        context.Request.Body = new MemoryStream(Encoding.UTF8.GetBytes(body));
        return context;
    }

    [Theory]
    [InlineData("POST", "application/x-www-form-urlencoded", true)]
    [InlineData("PUT", "application/x-www-form-urlencoded", true)]
    [InlineData("PATCH", "application/x-www-form-urlencoded; charset=UTF-8", true)]
    [InlineData("DELETE", "APPLICATION/X-WWW-FORM-URLENCODED", true)]
    [InlineData("GET", "application/x-www-form-urlencoded", false)]
    [InlineData("HEAD", "application/x-www-form-urlencoded", false)]
    [InlineData("OPTIONS", "application/x-www-form-urlencoded", false)]
    [InlineData("GET", "multipart/form-data; boundary=x", true)]
    [InlineData("PATCH", "multipart/form-data; boundary=x", true)]
    [InlineData("PUT", "application/json", false)]
    [InlineData("POST", "text/plain", false)]
    [InlineData("DELETE", null, false)]
    public void IsFormBodyTruthTable(string method, string? contentType, bool expected) =>
        Assert.Equal(expected, ServletParameters.IsFormBody(Context(method, contentType).Request));

    [Fact]
    public async Task PatchFormValuesFollowQueryValues()
    {
        var context = Context("PATCH", "application/x-www-form-urlencoded", "?id=1", "id=2&name=%E5%90%8D");
        var ids = await ServletParameters.GetAllAsync(context, "id");
        var names = await ServletParameters.GetAllAsync(context, "name");
        Assert.Equal(QueryThenForm, ids);
        Assert.Equal(DecodedName, names);
    }

    [Theory]
    [InlineData("POST", 2L * 1024 * 1024, true)]
    [InlineData("POST", 2L * 1024 * 1024 + 1, false)] // Tomcat maxPostSize：不读正文
    [InlineData("PUT", 2L * 1024 * 1024 + 1, true)] // FormContentFilter 没有这个上限
    public void PostFormOverMaxPostSizeIsNotRead(string method, long contentLength, bool expected)
    {
        var context = Context(method, "application/x-www-form-urlencoded");
        context.Request.ContentLength = contentLength;
        Assert.Equal(expected, ServletParameters.IsFormBody(context.Request));
    }

    [Fact]
    public async Task FormOverKeyLimitThrowsInvalidData()
    {
        var body = string.Join("&", Enumerable.Range(0, 1025).Select(index => $"k{index}=v"));
        var context = Context("PUT", "application/x-www-form-urlencoded", "?id=1", body);
        await Assert.ThrowsAsync<InvalidDataException>(() => ServletParameters.GetAllAsync(context, "id"));
    }
}
