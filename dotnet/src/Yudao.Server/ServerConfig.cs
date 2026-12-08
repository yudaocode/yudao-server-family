using System.Globalization;
using Microsoft.Extensions.Logging;
using Yudao.Framework.Captcha;
using Yudao.Framework.Push.Sse;

namespace Yudao.Server;

/// <summary>
/// 服务配置，环境变量与 Go、Rust 一致：
/// YUDAO_DATABASE_URL（必填，mysql://用户:密码@主机:端口/库名）、YUDAO_REDIS_URL（必填）、
/// YUDAO_SERVER_ADDR（默认 127.0.0.1:48080，端口 0 取随机端口，实际地址见「开始监听」一行）、YUDAO_TIME_ZONE（默认 Asia/Shanghai）、
/// YUDAO_CAPTCHA_ENABLE（默认 true）、YUDAO_CAPTCHA_TYPE（blockPuzzle 默认、clickWord、pictureWord）、
/// YUDAO_CAPTCHA_WATER_MARK（默认「芋道源码」）、YUDAO_LOG_LEVEL（debug/info/warn/error，默认 info）、
/// YUDAO_DATABASE_MAX_OPEN_CONNS（连接池上限，默认 20）、YUDAO_ENCRYPTOR_PASSWORD（字段加密密钥，默认同 Java）。
/// </summary>
internal sealed record ServerConfig
{
    public required string DatabaseUrl { get; init; }

    public required string RedisUrl { get; init; }

    public required string ServerAddr { get; init; }

    public required TimeZoneInfo TimeZone { get; init; }

    public required bool CaptchaEnable { get; init; }

    public required CaptchaType CaptchaType { get; init; }

    public required string CaptchaWaterMark { get; init; }

    public required LogLevel LogLevel { get; init; }

    public required int DatabaseMaxOpenConns { get; init; }

    /// <summary>yudao.access-log.enable（YUDAO_ACCESS_LOG_ENABLE，默认 true）：只管 API 访问日志，错误日志总是记录。</summary>
    public required bool AccessLogEnable { get; init; }

    /// <summary>
    /// yudao.sse.*：YUDAO_SSE_ENABLE（默认 false）、YUDAO_SSE_HEARTBEAT_INTERVAL（25s）、YUDAO_SSE_EMITTER_TIMEOUT（30m）、
    /// YUDAO_SSE_RETRY_INTERVAL（5s）、YUDAO_SSE_SEND_TIMEOUT（3s）、YUDAO_SSE_MAX_SEND_FAILURES（3），时长写法见 <see cref="SseOptions.ParseDuration"/>。
    /// </summary>
    public required SseOptions Sse { get; init; }

    /// <summary>
    /// mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认与 Java 相同）：加密字段（数据源配置的密码）的 AES 密钥，
    /// 只能是 16、24、32 字节，启动时由 <see cref="Yudao.Framework.Db.FieldEncryptor"/> 检查。
    /// </summary>
    public required string EncryptorPassword { get; init; }

    public static ServerConfig FromEnvironment(Func<string, string?> env)
    {
        string Required(string name) =>
            env(name) is { Length: > 0 } value ? value : throw new InvalidOperationException($"缺少环境变量 {name}");
        string Optional(string name, string fallback) => env(name) is { Length: > 0 } value ? value : fallback;

        var captchaTypeText = Optional("YUDAO_CAPTCHA_TYPE", "blockPuzzle");
        if (!CaptchaTypes.TryParse(captchaTypeText, out var captchaType))
        {
            throw new InvalidOperationException("YUDAO_CAPTCHA_TYPE 只能是 blockPuzzle、clickWord、pictureWord");
        }
        var maxConnsText = Optional("YUDAO_DATABASE_MAX_OPEN_CONNS", "20");
        if (!int.TryParse(maxConnsText, NumberStyles.None, CultureInfo.InvariantCulture, out var maxConns) || maxConns <= 0)
        {
            throw new InvalidOperationException("YUDAO_DATABASE_MAX_OPEN_CONNS 必须是正整数");
        }
        return new ServerConfig
        {
            DatabaseUrl = Required("YUDAO_DATABASE_URL"),
            RedisUrl = Required("YUDAO_REDIS_URL"),
            ServerAddr = Optional("YUDAO_SERVER_ADDR", "127.0.0.1:48080"),
            TimeZone = TimeZoneInfo.FindSystemTimeZoneById(Optional("YUDAO_TIME_ZONE", "Asia/Shanghai")),
            CaptchaEnable = ParseBool("YUDAO_CAPTCHA_ENABLE", env("YUDAO_CAPTCHA_ENABLE"), true),
            CaptchaType = captchaType,
            CaptchaWaterMark = Optional("YUDAO_CAPTCHA_WATER_MARK", "芋道源码"),
            LogLevel = ParseLogLevel(Optional("YUDAO_LOG_LEVEL", "info")),
            DatabaseMaxOpenConns = maxConns,
            AccessLogEnable = ParseBool("YUDAO_ACCESS_LOG_ENABLE", env("YUDAO_ACCESS_LOG_ENABLE"), true),
            Sse = ParseSse(env),
            EncryptorPassword = Optional("YUDAO_ENCRYPTOR_PASSWORD", Yudao.Framework.Db.FieldEncryptor.DefaultPassword),
        };
    }

    private static SseOptions ParseSse(Func<string, string?> env)
    {
        var defaults = new SseOptions();
        TimeSpan Duration(string name, TimeSpan fallback) =>
            env(name) is { Length: > 0 } value ? SseOptions.ParseDuration(name, value) : fallback;
        var maxFailures = defaults.MaxSendFailures;
        if (env("YUDAO_SSE_MAX_SEND_FAILURES") is { Length: > 0 } text
            && !int.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out maxFailures))
        {
            throw new InvalidOperationException("YUDAO_SSE_MAX_SEND_FAILURES 必须是整数");
        }
        var options = new SseOptions
        {
            Enable = ParseBool("YUDAO_SSE_ENABLE", env("YUDAO_SSE_ENABLE"), false),
            HeartbeatInterval = Duration("YUDAO_SSE_HEARTBEAT_INTERVAL", defaults.HeartbeatInterval),
            EmitterTimeout = Duration("YUDAO_SSE_EMITTER_TIMEOUT", defaults.EmitterTimeout),
            RetryInterval = Duration("YUDAO_SSE_RETRY_INTERVAL", defaults.RetryInterval),
            SendTimeout = Duration("YUDAO_SSE_SEND_TIMEOUT", defaults.SendTimeout),
            MaxSendFailures = maxFailures,
        };
        options.Validate();
        return options;
    }

    /// <summary>
    /// 布尔开关按 Go strconv.ParseBool 的取值（1、t、T、TRUE、true、True 及对应的假值），空值取默认，与 Go 实现一致。
    /// </summary>
    internal static bool ParseBool(string name, string? value, bool fallback) => value switch
    {
        null or "" => fallback,
        "1" or "t" or "T" or "TRUE" or "true" or "True" => true,
        "0" or "f" or "F" or "FALSE" or "false" or "False" => false,
        _ => throw new InvalidOperationException($"{name} 只能是布尔值"),
    };

    private static LogLevel ParseLogLevel(string value) => value.ToLowerInvariant() switch
    {
        "debug" => LogLevel.Debug,
        "info" => LogLevel.Information,
        "warn" => LogLevel.Warning,
        "error" => LogLevel.Error,
        _ => throw new InvalidOperationException("YUDAO_LOG_LEVEL 只能是 debug、info、warn、error"),
    };

    /// <summary>
    /// 拆分监听地址「主机:端口」。
    /// </summary>
    public (string Host, int Port) ParseServerAddr()
    {
        var index = ServerAddr.LastIndexOf(':');
        if (index <= 0 || !int.TryParse(ServerAddr[(index + 1)..], NumberStyles.None, CultureInfo.InvariantCulture, out var port)
            || port is < 0 or > 65535)
        {
            throw new InvalidOperationException("YUDAO_SERVER_ADDR 格式应为 主机:端口");
        }
        return (ServerAddr[..index].Trim('[', ']'), port);
    }
}
