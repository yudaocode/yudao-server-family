using System.Text.Encodings.Web;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting.Server;
using Microsoft.AspNetCore.Hosting.Server.Features;
using Yudao.Framework.Captcha;
using Yudao.Framework.Db;

namespace Yudao.Server;

/// <summary>
/// 启动时的配置日志与监听地址输出，Program 只做装配。
/// </summary>
internal static class StartupLog
{
    private static readonly JsonSerializerOptions ListenJsonOptions = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

#pragma warning disable CA1848, CA1873 // 启动时的几条日志不在热路径
    /// <summary>输出生效的配置；验证码水印缺字、社交平台改发地址时给出警告。</summary>
    internal static void LogConfig(ILogger logger, ServerConfig config, DbFactory dbFactory, IReadOnlyList<char> missingGlyphs)
    {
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
    }
#pragma warning restore CA1848, CA1873

    /// <summary>
    /// 输出实际监听地址。固定写标准输出，不受 YUDAO_LOG_LEVEL 影响：随机端口时运行入口（e2e/dotnet/run.sh）靠这一行发现地址。
    /// </summary>
    internal static void PrintListenAddress(IServiceProvider services, string configuredAddr)
    {
        var addresses = services.GetRequiredService<IServer>().Features.Get<IServerAddressesFeature>()?.Addresses ?? [];
        var address = addresses.Select(item => new Uri(item)).Select(uri => $"{uri.Host}:{uri.Port}").FirstOrDefault() ?? configuredAddr;
        Console.Out.WriteLine(JsonSerializer.Serialize(new { LogLevel = "Information", Category = "Yudao.Server", Message = "开始监听", addr = address },
            ListenJsonOptions));
        Console.Out.Flush();
    }
}
