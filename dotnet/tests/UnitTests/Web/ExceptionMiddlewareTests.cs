using System.Text.Json;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web;
using Yudao.Framework.Web.Exceptions;

namespace Yudao.UnitTests.Web;

/// <summary>
/// GlobalExceptionHandler 的两处兜底：ServiceException 的码是成功码时按系统异常返回（serviceExceptionHandler，Issue #1196），
/// 直接原因是 ServiceException 的异常按业务异常返回（defaultExceptionHandler）。
/// </summary>
public class ExceptionMiddlewareTests
{
    private static async Task<(int Code, string Msg)> InvokeAsync(Exception thrown)
    {
        var services = new ServiceCollection().AddOptions()
            .Configure<Microsoft.AspNetCore.Mvc.JsonOptions>(options => options.JsonSerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.CamelCase)
            .BuildServiceProvider();
        var context = new DefaultHttpContext { RequestServices = services };
        using var body = new MemoryStream();
        context.Response.Body = body;
        var middleware = new ExceptionMiddleware(_ => throw thrown, NullLogger<ExceptionMiddleware>.Instance);
        await middleware.InvokeAsync(context);
        Assert.Equal(StatusCodes.Status200OK, context.Response.StatusCode);
        using var document = JsonDocument.Parse(body.ToArray());
        return (document.RootElement.GetProperty("code").GetInt32(), document.RootElement.GetProperty("msg").GetString()!);
    }

    [Fact]
    public async Task ServiceExceptionKeepsCodeAndMessage()
    {
        Assert.Equal((1_002_003_003, "用户不存在"), await InvokeAsync(new ServiceException(1_002_003_003, "用户不存在")));
    }

    [Fact]
    public async Task SuccessCodeServiceExceptionIsSystemError()
    {
        Assert.Equal((500, "系统异常"), await InvokeAsync(new ServiceException(0, "成功")));
    }

    [Fact]
    public async Task DirectCauseServiceExceptionIsBusinessError()
    {
        Assert.Equal((1_002_003_003, "用户不存在"),
            await InvokeAsync(new InvalidOperationException("包装", new ServiceException(1_002_003_003, "用户不存在"))));
        Assert.Equal((500, "系统异常"), await InvokeAsync(new InvalidOperationException("包装", new ServiceException(0, "成功"))));
    }
}
