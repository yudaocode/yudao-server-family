using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.DependencyInjection;
using StackExchange.Redis;
using Xunit;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Excel;

[assembly: AssemblyFixture(typeof(Yudao.IntegrationTests.ServerFixture))]
// 各测试类共用同一个库和种子账号，按 admin 统计登录日志的断言不能与其它类并行
[assembly: CollectionBehavior(CollectionBehavior.CollectionPerAssembly)]

namespace Yudao.IntegrationTests;

/// <summary>
/// 真库集成测试的共享环境：连接串只从 YUDAO_IT_DATABASE_URL、YUDAO_IT_REDIS_URL 读取（由 scripts/integration-test.sh 启动本轮专用容器后传入），
/// 缺少时直接失败，不回落到任何默认库。按验证码关闭、开启各启动一个进程内服务（TestServer），两者共用同一个库。
/// </summary>
public sealed class ServerFixture : IAsyncLifetime
{
    public const string DatabaseUrlVariable = "YUDAO_IT_DATABASE_URL";
    public const string RedisUrlVariable = "YUDAO_IT_REDIS_URL";

    private WebApplicationFactory<Program>? _plain;
    private WebApplicationFactory<Program>? _captcha;
    private WebApplicationFactory<Program>? _singleConnection;

    /// <summary>验证码关闭、数据库连接池上限为 1 的服务（YUDAO_DATABASE_MAX_OPEN_CONNS=1）。</summary>
    public HttpClient SingleConnectionClient { get; private set; } = null!;

    /// <summary>验证码关闭的服务。</summary>
    public HttpClient Client { get; private set; } = null!;

    /// <summary>验证码开启（blockPuzzle）的服务。</summary>
    public HttpClient CaptchaClient { get; private set; } = null!;

    public DbFactory Db { get; private set; } = null!;

    /// <summary>本轮库是否为 PostgreSQL（YUDAO_IT_DATABASE_URL 的方言）。</summary>
    public bool IsPostgres => Db.Dialect == DbDialect.PostgreSql;

    /// <summary>本轮库是否为 SQL Server。</summary>
    public bool IsSqlServer => Db.Dialect == DbDialect.SqlServer;

    /// <summary>用例按 MySQL 写的造数、核对 SQL 换成本轮库可执行的写法（<see cref="TestSql"/>）。</summary>
    public string Sql(string mysql) => TestSql.For(Db.Dialect, mysql);

    public IConnectionMultiplexer Redis { get; private set; } = null!;

    public AppClock Clock { get; private set; } = null!;

    public IServiceProvider Services => _plain!.Services;

    /// <summary>验证码关闭的服务的 TestServer（建 WebSocket 客户端用）。</summary>
    public Microsoft.AspNetCore.TestHost.TestServer PlainServer => _plain!.Server;

    public async ValueTask InitializeAsync()
    {
        var databaseUrl = Required(DatabaseUrlVariable);
        var redisUrl = Required(RedisUrlVariable);

        // Program 启动时读取进程环境变量；两个服务依次启动，读完再改下一组
        Environment.SetEnvironmentVariable("YUDAO_DATABASE_URL", databaseUrl);
        Environment.SetEnvironmentVariable("YUDAO_REDIS_URL", redisUrl);
        Environment.SetEnvironmentVariable("YUDAO_TIME_ZONE", "Asia/Shanghai");
        Environment.SetEnvironmentVariable("YUDAO_LOG_LEVEL", "warn");
        Environment.SetEnvironmentVariable("YUDAO_CAPTCHA_TYPE", "blockPuzzle");

        Environment.SetEnvironmentVariable("YUDAO_CAPTCHA_ENABLE", "false");
        _plain = new WebApplicationFactory<Program>();
        Client = _plain.CreateClient();

        Environment.SetEnvironmentVariable("YUDAO_CAPTCHA_ENABLE", "true");
        _captcha = new WebApplicationFactory<Program>();
        CaptchaClient = _captcha.CreateClient();

        // 连接池上限为 1 的服务：事务内再借第二条连接会等到连接超时后失败，用来确认写入链只用一条连接
        Environment.SetEnvironmentVariable("YUDAO_CAPTCHA_ENABLE", "false");
        Environment.SetEnvironmentVariable("YUDAO_DATABASE_MAX_OPEN_CONNS", "1");
        _singleConnection = new WebApplicationFactory<Program>();
        SingleConnectionClient = _singleConnection.CreateClient();
        Environment.SetEnvironmentVariable("YUDAO_DATABASE_MAX_OPEN_CONNS", null);

        Db = _plain.Services.GetRequiredService<DbFactory>();
        Redis = _plain.Services.GetRequiredService<IConnectionMultiplexer>();
        Clock = new AppClock(TimeZoneInfo.FindSystemTimeZoneById("Asia/Shanghai"));
        await Task.CompletedTask;
    }

    public async ValueTask DisposeAsync()
    {
        Client?.Dispose();
        CaptchaClient?.Dispose();
        SingleConnectionClient?.Dispose();
        if (_plain is not null)
        {
            await _plain.DisposeAsync();
        }
        if (_singleConnection is not null)
        {
            await _singleConnection.DisposeAsync();
        }
        if (_captcha is not null)
        {
            await _captcha.DisposeAsync();
        }
    }

    private static string Required(string name)
    {
        var value = Environment.GetEnvironmentVariable(name);
        return string.IsNullOrWhiteSpace(value)
            ? throw new InvalidOperationException($"集成测试需要环境变量 {name}（用 scripts/integration-test.sh 启动专用容器后运行）")
            : value;
    }
}

/// <summary>
/// HTTP 调用与 CommonResult 解析的小工具。
/// </summary>
internal static class Http
{
    public static CancellationToken Ct => TestContext.Current.CancellationToken;

    public static async Task<JsonElement> SendAsync(HttpClient client, HttpMethod method, string url,
        object? json = null, long? tenantId = 1, string? token = null)
    {
        using var request = new HttpRequestMessage(method, url);
        if (json is not null)
        {
            request.Content = json switch
            {
                HttpContent content => content,
                string raw => new StringContent(raw, System.Text.Encoding.UTF8, "application/json"),
                _ => JsonContent.Create(json),
            };
        }
        if (tenantId is { } id)
        {
            request.Headers.Add("tenant-id", id.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
        if (token is not null)
        {
            request.Headers.Add("Authorization", "Bearer " + token);
        }
        using var response = await client.SendAsync(request, Ct);
        var body = await response.Content.ReadAsStringAsync(Ct);
        Assert.True(response.StatusCode == System.Net.HttpStatusCode.OK, $"HTTP {(int)response.StatusCode}: {body}");
        using var document = JsonDocument.Parse(body);
        return document.RootElement.Clone();
    }

    public static async Task<IReadOnlyList<ExcelRow>> GetExcelAsync(HttpClient client, string url, string token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        request.Headers.Add("tenant-id", "1");
        request.Headers.Add("Authorization", "Bearer " + token);
        using var response = await client.SendAsync(request, Ct);
        Assert.Equal(System.Net.HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("application/vnd.ms-excel", response.Content.Headers.ContentType?.MediaType);
        Assert.EndsWith(".xls", response.Content.Headers.ContentDisposition?.FileName, StringComparison.Ordinal);
        return XlsxReader.Read(await response.Content.ReadAsByteArrayAsync(Ct));
    }

    public static Task<JsonElement> GetAsync(HttpClient client, string url, long? tenantId = 1, string? token = null) =>
        SendAsync(client, HttpMethod.Get, url, null, tenantId, token);

    public static Task<JsonElement> PostAsync(HttpClient client, string url, object? json = null, long? tenantId = 1, string? token = null) =>
        SendAsync(client, HttpMethod.Post, url, json, tenantId, token);

    public static void AssertError(JsonElement result, int code, string msg)
    {
        Assert.Equal(code, result.GetProperty("code").GetInt32());
        Assert.Equal(msg, result.GetProperty("msg").GetString());
        Assert.Equal(JsonValueKind.Null, result.GetProperty("data").ValueKind);
    }

    public static JsonElement AssertSuccess(JsonElement result)
    {
        Assert.True(result.GetProperty("code").GetInt32() == 0, result.ToString());
        Assert.Equal("", result.GetProperty("msg").GetString());
        return result.GetProperty("data");
    }

    public static async Task<(long UserId, string AccessToken, string RefreshToken, long ExpiresTime)> LoginAsync(
        HttpClient client, string username = "admin", string password = "admin123", long tenantId = 1)
    {
        var data = AssertSuccess(await PostAsync(client, "/admin-api/system/auth/login",
            new { username, password }, tenantId));
        return (data.GetProperty("userId").GetInt64(), data.GetProperty("accessToken").GetString()!,
            data.GetProperty("refreshToken").GetString()!, data.GetProperty("expiresTime").GetInt64());
    }
}
