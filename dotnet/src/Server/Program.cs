using System.Net;
using System.Text.Json;
using Yudao.Framework.Captcha;
using Yudao.Framework.Common.Util.Time;
using Yudao.Framework.Db;
using Yudao.Framework.Protection;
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
if (config.JobClusterEnable)
{
    builder.Services.AddSingleton(new Yudao.Framework.Job.JobCluster(redis));
}
builder.Services.AddSingleton(new RedisAdminConnection(config.RedisUrl));
builder.Services.AddSingleton(new FieldEncryptor(config.EncryptorPassword));
builder.Services.AddSingleton(captcha);
builder.Services.AddYudaoWeb(clock).AddApplicationPart(typeof(SystemModule).Assembly).AddApplicationPart(typeof(InfraModule).Assembly);
if (config.OpenApiEnable)
{
    builder.Services.AddYudaoOpenApi();
}
builder.Services.AddSystemModule(new CaptchaOptions(config.CaptchaEnable), new SocialOptions(config.SocialApiBaseOverride), config.SmsCode);
builder.Services.AddInfraModule(config.DatabaseUrl);
builder.Services.AddYudaoApiLog(config.AccessLogEnable);
builder.Services.AddYudaoWebSocket(config.PushRecheck, config.WebSocketEnable);
builder.Services.AddYudaoSse(config.Sse);
builder.Services.AddYudaoMessageBus(Environment.GetEnvironmentVariable, config.WebSocketEnable, config.Sse.Enable);
builder.Services.AddYudaoProtection();

var app = builder.Build();
StartupLog.LogConfig(app.Services.GetRequiredService<ILoggerFactory>().CreateLogger("Yudao.Server"), config, dbFactory, missingGlyphs);

app.UseYudaoWeb();
if (config.OpenApiEnable)
{
    app.MapYudaoOpenApi();
}

app.Lifetime.ApplicationStarted.Register(() => StartupLog.PrintListenAddress(app.Services, config.ServerAddr));

await app.RunAsync();

/// <summary>
/// 供 WebApplicationFactory 引用的入口类型。
/// </summary>
public partial class Program;
