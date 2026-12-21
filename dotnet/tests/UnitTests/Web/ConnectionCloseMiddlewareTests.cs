using System.Text;
using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.Web;

/// <summary>
/// <see cref="ConnectionCloseMiddleware"/>：HTTP/1.1 带 Connection: close 时整包写出并补 Content-Length（Tomcat 连接将关闭时不分块），
/// 其它请求原样流式写出；缓存期间 Response.Clear 能清掉已写内容；SSE 不缓存。
/// </summary>
public class ConnectionCloseMiddlewareTests
{
    private static DefaultHttpContext Context(string protocol, string? connection, MemoryStream body)
    {
        var context = new DefaultHttpContext();
        context.Request.Protocol = protocol;
        if (connection is not null)
        {
            context.Request.Headers.Connection = connection;
        }
        context.Response.Body = body;
        return context;
    }

    [Theory]
    [InlineData("close")]
    [InlineData("Close")]
    [InlineData("keep-alive, close")]
    public async Task BuffersAndSetsContentLengthWhenClientCloses(string connection)
    {
        using var body = new MemoryStream();
        var context = Context("HTTP/1.1", connection, body);
        var middleware = new ConnectionCloseMiddleware(async http =>
        {
            http.Response.ContentType = "application/json";
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("{\"code\":0,"));
            await http.Response.Body.FlushAsync();
            Assert.Equal(0, body.Length); // flush 不提交
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("\"data\":true}"));
        });

        await middleware.InvokeAsync(context);

        Assert.Equal("{\"code\":0,\"data\":true}", Encoding.UTF8.GetString(body.ToArray()));
        Assert.Equal(body.Length, context.Response.ContentLength);
        Assert.Same(body, context.Response.Body);
    }

    [Theory]
    [InlineData("HTTP/1.1", null)]
    [InlineData("HTTP/1.1", "keep-alive")]
    [InlineData("HTTP/1.0", "close")]
    [InlineData("HTTP/2", "close")]
    public async Task StreamsOtherwise(string protocol, string? connection)
    {
        using var body = new MemoryStream();
        var context = Context(protocol, connection, body);
        var middleware = new ConnectionCloseMiddleware(async http =>
        {
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("abc"));
            Assert.Equal(3, body.Length);
        });

        await middleware.InvokeAsync(context);

        Assert.Null(context.Response.ContentLength);
    }

    [Fact]
    public async Task ClearDropsBufferedContent()
    {
        using var body = new MemoryStream();
        var context = Context("HTTP/1.1", "close", body);
        var middleware = new ConnectionCloseMiddleware(async http =>
        {
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("partial"));
            http.Response.Clear();
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("{\"code\":500}"));
        });

        await middleware.InvokeAsync(context);

        Assert.Equal("{\"code\":500}", Encoding.UTF8.GetString(body.ToArray()));
        Assert.Equal(body.Length, context.Response.ContentLength);
    }

    [Fact]
    public async Task EventStreamIsNotBuffered()
    {
        using var body = new MemoryStream();
        var context = Context("HTTP/1.1", "close", body);
        var middleware = new ConnectionCloseMiddleware(async http =>
        {
            http.Response.ContentType = "text/event-stream";
            await http.Response.Body.WriteAsync(Encoding.UTF8.GetBytes("data:x\n\n"));
            Assert.Equal(8, body.Length);
        });

        await middleware.InvokeAsync(context);

        Assert.Null(context.Response.ContentLength);
    }
}
