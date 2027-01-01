using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;
using Xunit;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.Web;

/// <summary>
/// Tomcat 与 StrictHttpFirewall 的默认拒绝项（e2e test_infra_file.FileUploadTest.test_download_errors、
/// test_file_content.FileUploadDownloadTest.test_download_paths；方法、编码与特殊字符取自固定 Java 的 Tomcat 10.1.55、Spring Security 6.5.11
/// 实跑）：HTTP 400、空响应体、不进入后续处理；查询串只查未编码的字符。
/// </summary>
public class RequestFirewallTests
{
    [Theory]
    [InlineData("/admin-api/infra/file/1/get/..%2Fx.png")]
    [InlineData("/admin-api/infra/file/1/get/a%2fx.png")]
    [InlineData("/admin-api/infra/file/1/get/a/./x.png")]
    [InlineData("/admin-api/infra/file/1/get/a/../x.png")]
    [InlineData("/admin-api//system/user/page")]
    [InlineData("/admin-api/infra/file/1/get/a/.")]
    [InlineData("/admin-api/infra/file/1/get/a/..")]
    [InlineData("/admin-api/x;jsessionid=1")]
    [InlineData("/a%3Bb")]
    [InlineData("/a%2E%2E/b")]
    [InlineData("/a%5Cb")]
    [InlineData("/a\\b")]
    [InlineData("/a%25b")]
    [InlineData("/a%00b")]
    [InlineData("/a%0Ab")]
    [InlineData("/a%0db")]
    [InlineData("/a%E2%80%A8b")]
    [InlineData("/a\u007fb")]
    [InlineData("/a中b")]
    [InlineData("/a%")]
    [InlineData("/a%4")]
    [InlineData("/a%zzb")]
    [InlineData("/a%80b")]
    [InlineData("/a%ffb")]
    [InlineData("/a%C0%AEb")]
    [InlineData("/a%E2%80")]
    [InlineData("/a%ED%A0%80b")]
    [InlineData("/a%F4%90%80%80b")]
    [InlineData("/a?q=\u0001")]
    [InlineData("/a?ids[]=1")]
    [InlineData("http://127.0.0.1:48080/admin-api/a/./b")]
    public async Task RejectsWithEmptyBadRequest(string target)
    {
        var (context, routed) = await InvokeAsync(target);
        Assert.False(routed);
        Assert.Equal(StatusCodes.Status400BadRequest, context.Response.StatusCode);
        Assert.Equal(0, context.Response.Body.Length);
    }

    [Theory]
    [InlineData("/admin-api/infra/file/1/get/a/x.png")]
    [InlineData("/admin-api/infra/file/1/get/%E4%B8%AD.png")]
    [InlineData("/admin-api/infra/file/1/get/a%E2%80%A7%C2%85%F0%9F%98%80%EF%BF%BF.png")]
    [InlineData("/admin-api/infra/file/1/get/a%01%5B%7B%22.png")]
    [InlineData("/admin-api/x?a=..%2F;b=//")]
    [InlineData("/admin-api/x?ids%5B%5D=1&a=%zz%ff%e2%80%a8")]
    [InlineData("/admin-api/infra/file/1/get/a+b.png")]
    [InlineData("/admin-api/infra/file/1/get/.hidden/x.png")]
    [InlineData("/admin-api/infra/file/1/get/C:/x.png")]
    [InlineData("/admin-api/system/tenant/simple-list/")]
    [InlineData("http://127.0.0.1:48080/admin-api/a/b?x=//")]
    public async Task PassesNormalPaths(string target)
    {
        var (_, routed) = await InvokeAsync(target);
        Assert.True(routed);
    }

    [Theory]
    [InlineData('"')]
    [InlineData('#')]
    [InlineData('<')]
    [InlineData('>')]
    [InlineData('[')]
    [InlineData('\\')]
    [InlineData(']')]
    [InlineData('^')]
    [InlineData('`')]
    [InlineData('{')]
    [InlineData('|')]
    [InlineData('}')]
    public async Task RejectsUnencodedCharacters(char c)
    {
        Assert.False((await InvokeAsync($"/a{c}b")).Routed);
        Assert.False((await InvokeAsync($"/a?q={c}")).Routed);
    }

    [Theory]
    [InlineData("DELETE", true)]
    [InlineData("GET", true)]
    [InlineData("HEAD", true)]
    [InlineData("OPTIONS", true)]
    [InlineData("PATCH", true)]
    [InlineData("POST", true)]
    [InlineData("PUT", true)]
    [InlineData("CONNECT", false)]
    [InlineData("TRACE", false)]
    [InlineData("PROPFIND", false)]
    [InlineData("FOO", false)]
    [InlineData("get", false)]
    public async Task PassesOnlyStandardMethods(string method, bool passed)
    {
        var (context, routed) = await InvokeAsync("/admin-api/system/user/page", method);
        Assert.Equal(passed, routed);
        var expectedStatus = method == "CONNECT"
            ? StatusCodes.Status501NotImplemented
            : passed ? StatusCodes.Status200OK : StatusCodes.Status400BadRequest;
        Assert.Equal(expectedStatus, context.Response.StatusCode);
    }

    [Fact]
    public async Task OptionsAsteriskReturnsAllowWithoutRouting()
    {
        var (context, routed) = await InvokeAsync("*", "OPTIONS");
        Assert.False(routed);
        Assert.Equal(StatusCodes.Status200OK, context.Response.StatusCode);
        Assert.Equal("GET,CONNECT", context.Response.Headers.Allow.ToString());
        Assert.Equal(0, context.Response.Body.Length);
    }

    [Fact]
    public void FallsBackToEncodedPathWithoutRawTarget()
    {
        var context = new DefaultHttpContext();
        context.Request.Path = "/a/b c";
        context.Features.Get<IHttpRequestFeature>()!.RawTarget = "";
        Assert.Equal("/a/b%20c", RequestFirewallMiddleware.RawPath(context));
    }

    private static async Task<(DefaultHttpContext Context, bool Routed)> InvokeAsync(string target, string method = "GET")
    {
        var context = new DefaultHttpContext();
        var query = target.IndexOf('?', StringComparison.Ordinal);
        context.Request.Method = method;
        context.Request.QueryString = new QueryString(query < 0 ? "" : target[query..]);
        context.Response.Body = new MemoryStream();
        context.Features.Get<IHttpRequestFeature>()!.RawTarget = target;
        var routed = false;
        var middleware = new RequestFirewallMiddleware(_ =>
        {
            routed = true;
            return Task.CompletedTask;
        });
        await middleware.InvokeAsync(context);
        return (context, routed);
    }
}
