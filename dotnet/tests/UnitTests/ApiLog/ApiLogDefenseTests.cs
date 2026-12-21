using System.Collections.Concurrent;
using System.Text;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Web;

namespace Yudao.UnitTests.ApiLog;

/// <summary>
/// API 日志的家族防御取舍（dotnet/AGENTS.md 第 13 节），只用合成值：异常列与应用日志只记安全摘要、敏感键名归一后删除、
/// 请求方控制的列截到列宽保住记录、下游抛出时照样写访问日志并抛出原异常。
/// </summary>
public class ApiLogDefenseTests
{
    private const string Secret = "synthetic-secret-7f3a";

    private sealed class RecordingWriter : IApiLogWriter
    {
        public ConcurrentQueue<ApiAccessLogRecord> Access { get; } = new();

        public Task CreateApiAccessLogAsync(ApiAccessLogRecord record, CancellationToken cancellationToken)
        {
            Access.Enqueue(record);
            return Task.CompletedTask;
        }

        public Task CreateApiErrorLogAsync(ApiErrorLogRecord record, CancellationToken cancellationToken) => Task.CompletedTask;
    }

    private static Exception Thrown(Func<Exception> create)
    {
        try
        {
            throw create();
        }
#pragma warning disable CA1031 // 取得带调用栈的异常
        catch (Exception exception)
#pragma warning restore CA1031
        {
            return exception;
        }
    }

    [Fact]
    public void ErrorLogColumnsKeepTypeAndStackButNotMessages()
    {
        var exception = Thrown(() => new InvalidOperationException("外层 " + Secret, new FormatException("内层 " + Secret)));
        var record = ApiLogExceptions.Fill(new ApiErrorLogRecord { RequestMethod = "GET", RequestUrl = "/x" }, exception);

        Assert.Equal("System.InvalidOperationException", record.ExceptionName);
        Assert.Equal("InvalidOperationException", record.ExceptionMessage);
        Assert.Equal("FormatException", record.ExceptionRootCauseMessage);
        Assert.StartsWith("System.InvalidOperationException\n   at ", record.ExceptionStackTrace, StringComparison.Ordinal);
        Assert.Contains(" ---> System.FormatException\n", record.ExceptionStackTrace, StringComparison.Ordinal);
        Assert.Equal(nameof(ApiLogDefenseTests), record.ExceptionClassName.Split('.')[^1]);
        foreach (var text in new[] { record.ExceptionMessage, record.ExceptionRootCauseMessage, record.ExceptionStackTrace })
        {
            Assert.DoesNotContain(Secret, text, StringComparison.Ordinal);
        }
    }

    /// <summary>只有加了 SafeMessage 标记的固定文案异常在摘要里带消息（E2E test_unparsable_file_url_error_hides_url）。</summary>
    [Fact]
    public void MarkedFixedMessageIsKeptInSummary()
    {
        var marked = Thrown(() => SafeMessage.Mark(new FormatException("文件 URL 无法解析")));
        var record = ApiLogExceptions.Fill(new ApiErrorLogRecord { RequestMethod = "POST", RequestUrl = "/x" }, marked);
        Assert.Equal("FormatException: 文件 URL 无法解析", record.ExceptionMessage);
        Assert.Equal("FormatException: 文件 URL 无法解析", record.ExceptionRootCauseMessage);
        Assert.StartsWith("System.FormatException [FormatException: 文件 URL 无法解析]\n", record.ExceptionStackTrace, StringComparison.Ordinal);

        var wrapped = Thrown(() => new InvalidOperationException("外层 " + Secret, SafeMessage.Mark(new FormatException("固定文案"))));
        var outer = ApiLogExceptions.Fill(new ApiErrorLogRecord(), wrapped);
        Assert.Equal("InvalidOperationException", outer.ExceptionMessage);
        Assert.Equal("FormatException: 固定文案", outer.ExceptionRootCauseMessage);
        Assert.DoesNotContain(Secret, outer.ExceptionStackTrace, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData("Password")]
    [InlineData("PASSWORD")]
    [InlineData("password[]")]
    [InlineData("password[0]")]
    [InlineData("user.password")]
    [InlineData("user[password]")]
    [InlineData("refresh-token")]
    [InlineData("ACCESS_TOKEN")]
    [InlineData("client secret")]
    [InlineData("private_key_passphrase")]
    public void SanitizeKeyAliasesAreRemoved(string key)
    {
        Assert.True(ApiLogParams.IsSanitizeKey(key, null), key);
        var json = new ParamMap([(key, [Secret]), ("name", ["n"])]).ToJson(null);
        Assert.Equal("{\"name\":\"n\"}", json);
    }

    [Theory]
    [InlineData("tokenType")]
    [InlineData("passwordHint")]
    [InlineData("accessKeyId")]
    [InlineData("name")]
    [InlineData("[]")]
    public void OrdinaryKeysAreKept(string key) => Assert.False(ApiLogParams.IsSanitizeKey(key, null), key);

    [Fact]
    public void RouteSanitizeKeysAreNormalizedToo()
    {
        Assert.True(ApiLogParams.IsSanitizeKey("Value", ["value"]));
        Assert.True(ApiLogParams.IsSanitizeKey("config[value]", ["value"]));
        Assert.False(ApiLogParams.IsSanitizeKey("values", ["value"]));
    }

    [Fact]
    public void JsonBodyAliasesAreRemovedAtAnyDepth()
    {
        var body = Encoding.UTF8.GetBytes(
            $$"""{"Password":"{{Secret}}","user":{"Client-Secret":"{{Secret}}","name":"n"},"list":[{"API_KEY":"{{Secret}}","k":1}]}""");
        Assert.Equal("{\"user\":{\"name\":\"n\"},\"list\":[{\"k\":1}]}", JacksonSanitizer.Sanitize(body, null));
    }

    [Fact]
    public void RequestControlledColumnsFollowMySqlWriteResult()
    {
        // 超宽且溢出部分不全是空白：留前缀加第一个非空白字符，仍然超宽，整行写库失败（Java 这条日志不落库）
        var bounded = ApiLogBounds.Bound(new ApiAccessLogRecord
        {
            RequestMethod = "GET",
            RequestUrl = "/" + new string('u', 300),
            UserIp = new string('1', 60),
            UserAgent = new string('a', 600),
        });
        Assert.Equal((256, 51, 513), (bounded.RequestUrl.Length, bounded.UserIp.Length, bounded.UserAgent.Length));
        // 溢出部分只有空白：MySQL 截掉尾部空白后照常写入
        var spaces = ApiLogBounds.Bound(new ApiAccessLogRecord { RequestMethod = "GET", RequestUrl = "/x", UserIp = "1.2.3.4" + new string(' ', 60) });
        Assert.Equal("1.2.3.4" + new string(' ', 43), spaces.UserIp);
    }

    [Fact]
    public async Task DownstreamExceptionStillWritesAccessLogAndRethrows()
    {
        var writer = new RecordingWriter();
        var dispatcher = new ApiLogDispatcher(writer, NullLogger<ApiLogDispatcher>.Instance, 16, 1);
        await using var services = new ServiceCollection()
            .AddSingleton(dispatcher)
            .AddSingleton(new AppClock(TimeZoneInfo.Utc))
            .BuildServiceProvider();
        var context = new DefaultHttpContext { RequestServices = services };
        context.Request.Method = "GET";
        context.Request.Path = "/admin-api/system/defense";
        context.Request.QueryString = new QueryString("?marker=m1&password=" + Secret);
        var middleware = new ApiLogMiddleware(_ => throw new InvalidOperationException("下游 " + Secret), NullLogger<ApiLogMiddleware>.Instance);

        var thrown = await Assert.ThrowsAsync<InvalidOperationException>(() => middleware.InvokeAsync(context));
        Assert.Equal("下游 " + Secret, thrown.Message);
        await dispatcher.StopAsync(TestContext.Current.CancellationToken);

        var record = Assert.Single(writer.Access);
        Assert.Equal((500, "InvalidOperationException"), (record.ResultCode, record.ResultMsg));
        Assert.Contains("m1", record.RequestParams!, StringComparison.Ordinal);
        Assert.DoesNotContain(Secret, record.RequestParams!, StringComparison.Ordinal);
    }
}
