using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Features;
using Xunit;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.Web;

/// <summary>
/// Tomcat 的编码斜杠与 StrictHttpFirewall 的默认拒绝项（e2e test_infra_file.FileUploadTest.test_download_errors、
/// test_file_content.FileUploadDownloadTest.test_download_paths，Java 9be291b8）：HTTP 400、空响应体、不进入后续处理；查询串不检查。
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
    [InlineData("/admin-api/x?a=..%2F;b=//")]
    [InlineData("/admin-api/infra/file/1/get/a+b.png")]
    [InlineData("/admin-api/infra/file/1/get/.hidden/x.png")]
    [InlineData("/admin-api/infra/file/1/get/C:/x.png")]
    [InlineData("/admin-api/system/tenant/simple-list/")]
    [InlineData("http://127.0.0.1:48080/admin-api/a/b?x=//")]
    [InlineData("*")]
    public async Task PassesNormalPaths(string target)
    {
        var (_, routed) = await InvokeAsync(target);
        Assert.True(routed);
    }

    [Fact]
    public void FallsBackToEncodedPathWithoutRawTarget()
    {
        var context = new DefaultHttpContext();
        context.Request.Path = "/a/b c";
        context.Features.Get<IHttpRequestFeature>()!.RawTarget = "";
        Assert.Equal("/a/b%20c", RequestFirewallMiddleware.RawPath(context));
    }

    private static async Task<(DefaultHttpContext Context, bool Routed)> InvokeAsync(string target)
    {
        var context = new DefaultHttpContext();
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
