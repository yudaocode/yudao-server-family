using System.Net;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Yudao.Framework.Captcha;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Redis;
using Yudao.Framework.Sse;
using Yudao.Framework.Web;
using Yudao.Framework.WebSocket;
using Yudao.Module.Infra;
using Yudao.Module.System;
using Yudao.Module.System.Auth;
using Yudao.Module.System.Social;
using Yudao.Server;

var config = ServerConfig.FromEnvironment(Environment.GetEnvironmentVariable);
var builder = WebApplication.CreateBuilder(new WebApplicationOptions { Args = args, ContentRootPath = AppContext.BaseDirectory });

builder.Logging.ClearProviders();
builder.Logging.AddJsonConsole(options =>
{
    options.IncludeScopes = false;
    options.TimestampFormat = "yyyy-MM-ddTHH:mm:ss.fffzzz";
    options.JsonWriterOptions = new JsonWriterOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
});
builder.Logging.SetMinimumLevel(config.LogLevel);
builder.Logging.AddFilter("Microsoft.AspNetCore", config.LogLevel > LogLevel.Warning ? config.LogLevel : LogLevel.Warning);

var (host, port) = config.ParseServerAddr();
builder.WebHost.ConfigureKestrel(options =>
{
    options.Listen(IPAddress.Parse(host == "localhost" ? "127.0.0.1" : host), port);
    options.Limits.MaxRequestBodySize = 32L * 1024 * 1024 + 1024;
    options.Limits.RequestHeadersTimeout = TimeSpan.FromSeconds(10);
    options.Limits.KeepAliveTimeout = TimeSpan.FromSeconds(60);
    options.AddServerHeader = false;
});

var clock = new AppClock(config.TimeZone);
var dbFactory = DbFactory.FromUrl(config.DatabaseUrl, config.DatabaseMaxOpenConns);
await SchemaCheck.CheckColumnsAsync(dbFactory.Create(), SystemModule.RequiredColumns);
await SchemaCheck.CheckColumnsAsync(dbFactory.Create(), InfraModule.RequiredColumns);
var redis = await RedisConnections.ConnectAsync(config.RedisUrl);
var captcha = CaptchaEngine.Create(config.CaptchaType, config.CaptchaWaterMark, new RedisCaptchaStore(redis), out var missingGlyphs);

builder.Services.AddSingleton(dbFactory);
builder.Services.AddSingleton(redis);
builder.Services.AddSingleton(new RedisAdminConnection(config.RedisUrl));
builder.Services.AddSingleton(new FieldEncryptor(config.EncryptorPassword));
builder.Services.AddSingleton(captcha);
builder.Services.AddYudaoWeb(clock).AddApplicationPart(typeof(SystemModule).Assembly).AddApplicationPart(typeof(InfraModule).Assembly);
builder.Services.AddSystemModule(new CaptchaOptions(config.CaptchaEnable), new SocialOptions(config.SocialApiBaseOverride), config.SmsCode);
builder.Services.AddInfraModule(config.DatabaseUrl);
builder.Services.AddYudaoApiLog(config.AccessLogEnable);
builder.Services.AddYudaoWebSocket();
builder.Services.AddYudaoSse(config.Sse);

var app = builder.Build();
var logger = app.Services.GetRequiredService<ILoggerFactory>().CreateLogger("Yudao.Server");
#pragma warning disable CA1848, CA1873 // 启动时的几条日志不在热路径
logger.LogInformation("时区 timeZone={TimeZone}", config.TimeZone.Id);
logger.LogInformation("主库 dialect={Dialect}", dbFactory.Dialect);
logger.LogInformation("验证码 enable={Enable} type={Type}", config.CaptchaEnable, CaptchaTypes.ToJavaName(config.CaptchaType));
logger.LogInformation("API 访问日志 enable={Enable}", config.AccessLogEnable);
logger.LogInformation("短信验证码范围 begin={Begin} end={End}", config.SmsCode.BeginCode, config.SmsCode.EndCode);
logger.LogInformation(
    "SSE enable={Enable} heartbeatInterval={Heartbeat} emitterTimeout={EmitterTimeout} retryInterval={Retry} sendTimeout={SendTimeout} "
    + "maxSendFailures={MaxSendFailures}", config.Sse.Enable, config.Sse.HeartbeatInterval, config.Sse.EmitterTimeout, config.Sse.RetryInterval, config.Sse.SendTimeout,
    config.Sse.MaxSendFailures);
if (missingGlyphs.Count > 0)
{
    logger.LogWarning("验证码水印含内置字体没有的字符，这些字符不会显示 missing={Missing}", new string([.. missingGlyphs]));
}
if (config.SocialApiBaseOverride is { } socialOverride)
{
    logger.LogWarning("社交平台请求改发到 {Override}（YUDAO_SOCIAL_API_BASE_OVERRIDE，只供测试）", socialOverride);
}
#pragma warning restore CA1848, CA1873

app.UseYudaoWeb();

app.Lifetime.ApplicationStarted.Register(() =>
{
    var addresses = app.Services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()?.Addresses ?? [];
    var address = addresses.Select(item => new Uri(item)).Select(uri => $"{uri.Host}:{uri.Port}").FirstOrDefault() ?? config.ServerAddr;
    // 监听地址固定输出，不受 YUDAO_LOG_LEVEL 影响：随机端口时运行入口（e2e/dotnet/run.sh）靠这一行发现地址
    Console.Out.WriteLine(JsonSerializer.Serialize(new { LogLevel = "Information", Category = "Yudao.Server", Message = "开始监听", addr = address },
        new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }));
    Console.Out.Flush();
});

await app.RunAsync();

/// <summary>
/// 供 WebApplicationFactory 引用的入口类型。
/// </summary>
public partial class Program;
