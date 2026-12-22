using System.Text.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Mvc.Controllers;
using Microsoft.AspNetCore.Routing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Xunit;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.DataPermission;
using Yudao.Framework.Security;
using Yudao.Framework.Sse;
using Yudao.Framework.Web;
using Yudao.Module.Infra;
using Yudao.Module.System;
using Yudao.Server;

namespace Yudao.UnitTests.Web;

public class OpenApiTests
{
    [Theory]
    [InlineData(true, true)]
    [InlineData(true, false)]
    [InlineData(false, false)]
    public async Task DocumentRespectsSecurityGuardAsync(bool enabled, bool sse)
    {
        var config = ServerConfig.FromEnvironment(name => name switch
        {
            "YUDAO_DATABASE_URL" => "mysql://u:p@127.0.0.1:1/db",
            "YUDAO_REDIS_URL" => "redis://127.0.0.1:1/0",
            "YUDAO_OPENAPI_ENABLE" when enabled => "true",
            "YUDAO_SSE_ENABLE" when sse => "true",
            _ => null
        });
        Assert.Equal(enabled, config.OpenApiEnable);
        var token = TestContext.Current.CancellationToken;
        var builder = WebApplication.CreateBuilder();
        builder.WebHost.UseTestServer();
        builder.Services.AddYudaoWeb(new AppClock(TimeZoneInfo.Utc))
            .AddApplicationPart(typeof(SystemModule).Assembly).AddApplicationPart(typeof(InfraModule).Assembly);
        builder.Services.AddSingleton<ISecurityBackend, Backend>();
        builder.Services.AddSingleton<IApiLogWriter, Backend>();
        builder.Services.AddYudaoApiLog(false);
        builder.Services.AddYudaoSse(config.Sse);
        if (config.OpenApiEnable)
        {
            builder.Services.AddYudaoOpenApi();
        }
        await using var app = builder.Build();
        app.UseYudaoWeb();
        if (config.OpenApiEnable)
        {
            app.MapYudaoOpenApi();
        }
        await app.StartAsync(token);
        using var client = app.GetTestClient();
        var text = await client.GetStringAsync("/v3/api-docs", token);
        using var document = JsonDocument.Parse(text);
        var root = document.RootElement;
        if (!enabled)
        {
            Assert.Equal(401, root.GetProperty("code").GetInt32());
            return;
        }
        var paths = root.GetProperty("paths");
        Assert.Equal(sse, paths.TryGetProperty("/infra/sse/connect", out _));
        var endpoints = app.Services.GetRequiredService<EndpointDataSource>().Endpoints.OfType<RouteEndpoint>();
        foreach (var endpoint in endpoints.Where(item => item.Metadata.GetMetadata<ControllerActionDescriptor>() is not null))
        {
            var route = "/" + endpoint.RoutePattern.RawText!.Replace("{**", "{", StringComparison.Ordinal);
            foreach (var method in endpoint.Metadata.GetMetadata<HttpMethodMetadata>()?.HttpMethods ?? [])
            {
                if (method != "HEAD")
                {
                    Assert.True(paths.GetProperty(route).TryGetProperty(method.ToLowerInvariant(), out _), route);
                }
            }
        }
        var login = paths.GetProperty("/admin-api/system/auth/login").GetProperty("post");
        Assert.True(login.GetProperty("x-permit-all").GetBoolean());
        Assert.True(login.GetProperty("requestBody").GetProperty("required").GetBoolean());
        var schemas = root.GetProperty("components").GetProperty("schemas");
        var required = schemas.GetProperty("AuthLoginReqVO").GetProperty("required").EnumerateArray().Select(item => item.GetString());
        Assert.Contains("username", required);
        Assert.Contains("password", required);
        Assert.Equal("int64", schemas.GetProperty("AuthLoginRespVO").GetProperty("properties").GetProperty("expiresTime").GetProperty("format").GetString());
        var refresh = paths.GetProperty("/admin-api/system/auth/refresh-token").GetProperty("post").GetProperty("parameters");
        Assert.Contains(refresh.EnumerateArray(), item => item.GetProperty("name").GetString() == "refreshToken"
            && item.GetProperty("in").GetString() == "query" && item.GetProperty("required").GetBoolean());
        foreach (var path in paths.EnumerateObject())
        {
            foreach (var operation in path.Value.EnumerateObject())
            {
                // 没写 [Tags] 时分组是控制器的英文类名
                Assert.True(operation.Value.TryGetProperty("summary", out var summary) && summary.GetString()!.Length > 0, path.Name + " 没有说明");
                Assert.DoesNotContain(operation.Value.GetProperty("tags").EnumerateArray(), item => item.GetString()!.All(char.IsAscii));
                Assert.True(operation.Value.GetProperty("responses").TryGetProperty("200", out _), path.Name + " 没有成功响应");
                if (operation.Value.TryGetProperty("parameters", out var parameters))
                {
                    Assert.Distinct(parameters.EnumerateArray().Select(item => (item.GetProperty("name").GetString(), item.GetProperty("in").GetString())));
                }
            }
        }
        Assert.Contains("Authorization", paths.GetProperty("/admin-api/system/user/page").GetProperty("get")
            .GetProperty("security")[0].EnumerateObject().Select(item => item.Name));
    }

    private sealed class Backend : ISecurityBackend, IApiLogWriter
    {
        public Task<LoginUser?> CheckAccessTokenAsync(string token, CancellationToken cancellationToken) => throw new NotSupportedException();
        public Task<bool> HasAnyPermissionsAsync(LoginUser user, long tenantId, IReadOnlyList<string> permissions, CancellationToken cancellationToken) => throw new NotSupportedException();
        public Task ValidTenantAsync(long tenantId, CancellationToken cancellationToken) => throw new NotSupportedException();
        public Task<DeptDataPermissionResp> GetDeptDataPermissionAsync(long tenantId, long userId, CancellationToken cancellationToken) => throw new NotSupportedException();
        public Task CreateApiAccessLogAsync(ApiAccessLogRecord record, CancellationToken cancellationToken) => Task.CompletedTask;
        public Task CreateApiErrorLogAsync(ApiErrorLogRecord record, CancellationToken cancellationToken) => Task.CompletedTask;
    }
}
