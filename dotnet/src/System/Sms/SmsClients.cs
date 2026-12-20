using System.Globalization;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using Yudao.Framework.ApiLog;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Common.Util;
using Yudao.Framework.Web.Json;

namespace Yudao.Module.System.Sms;

/// <summary>渠道编码（Java SmsChannelEnum）与模板审核状态（SmsTemplateAuditStatusEnum）。</summary>
internal static class SmsChannels
{
    public const string DebugDingTalk = "DEBUG_DING_TALK";
    public const string Aliyun = "ALIYUN";
    public const string Tencent = "TENCENT";
    public const string Huawei = "HUAWEI";
    public const string Qiniu = "QINIU";

    public const int AuditChecking = 1;
    public const int AuditSuccess = 2;
    public const int AuditFail = 3;

    public static bool IsKnown(string? code) => code is DebugDingTalk or Aliyun or Tencent or Huawei or Qiniu;
}

/// <summary>渠道配置，对应 Java SmsChannelProperties（由 SmsChannelDO 复制）。</summary>
internal sealed record SmsChannelProperties(long Id, string? Signature, string? Code, string? ApiKey, string? ApiSecret, string? CallbackUrl);

/// <summary>发送结果，对应 Java SmsSendRespDTO。</summary>
internal sealed record SmsSendResult(bool Success, string? ApiCode = null, string? ApiMsg = null, string? ApiRequestId = null,
    string? SerialNo = null);

/// <summary>接收结果，对应 Java SmsReceiveRespDTO。ReceiveTime 是服务时区的墙上时间（Java LocalDateTime）。</summary>
internal sealed record SmsReceiveResult(bool? Success, string? ErrorCode, string? ErrorMsg, string? Mobile, DateTime? ReceiveTime, string? SerialNo,
    long? LogId);

/// <summary>渠道侧的短信模板，对应 Java SmsTemplateRespDTO。</summary>
internal sealed record SmsTemplateResult(string? Id, string? Content, int? AuditStatus, string? AuditReason);

/// <summary>渠道客户端，对应 Java SmsClient。异常对应 Java 抛出的异常（<see cref="JavaException"/> 或 <see cref="SmsChannelException"/>）。</summary>
internal interface ISmsClient
{
    Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken);

    IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text);

    /// <summary>查询渠道侧模板，null 表示不存在。</summary>
    Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken);
}

/// <summary>
/// 创建客户端时的可替换项。HttpClient 为 null 时用 <see cref="SmsClients.DefaultHttpClient"/>；Timeout 是一次请求（含读取响应体）的
/// 整体时限；Now、Uuid 是签名用的当前时间与随机数；RewriteUrl 只用于测试，把渠道地址改成本地地址，Host 头仍是渠道的域名。
/// </summary>
internal sealed record SmsClientOptions(
    TimeZoneInfo TimeZone,
    HttpClient? HttpClient = null,
    TimeSpan? Timeout = null,
    Func<DateTimeOffset>? Now = null,
    Func<string>? Uuid = null,
    Func<string, string>? RewriteUrl = null);

/// <summary>
/// 五个短信渠道的客户端，对应 Java framework/sms/core/client/impl 下的 AliyunSmsClient、TencentSmsClient、HuaweiSmsClient、
/// QiniuSmsClient、DebugDingTalkSmsClient 与 SmsClientFactoryImpl#createSmsClient（规则与签名向量取自 Go
/// <c>system/sms/client.go</c>）。与 Java 一致，不看响应状态码，按响应体 JSON 解析；传输失败只给出固定的阶段文案，不带请求地址
/// （钉钉的 access_token 在 URL 里）与底层异常。
/// </summary>
internal static class SmsClients
{
    /// <summary>一次请求的整体时限（Hutool 默认不限时）。</summary>
    public static readonly TimeSpan DefaultTimeout = TimeSpan.FromSeconds(30);

    /// <summary>渠道响应体的读取上限，超出按读取失败处理。</summary>
    internal const int MaxResponseBytes = 8 << 20;

    private static readonly Lazy<HttpClient> SharedClient = new(() => new HttpClient(CreateHandler()) { Timeout = Timeout.InfiniteTimeSpan });

    /// <summary>渠道请求共用的 HttpClient：连接 10 秒，不跟随重定向（签名过的请求不应转发到别的地址）。</summary>
    public static HttpClient DefaultHttpClient => SharedClient.Value;

    internal static SocketsHttpHandler CreateHandler() => new()
    {
        AllowAutoRedirect = false,
        ConnectTimeout = TimeSpan.FromSeconds(10),
        PooledConnectionIdleTimeout = TimeSpan.FromSeconds(60),
        AutomaticDecompression = DecompressionMethods.None,
        UseCookies = false,
    };

    /// <summary>按渠道编码创建客户端，参数断言与异常文案同 Java 各构造函数。</summary>
    public static ISmsClient Create(SmsChannelProperties properties, SmsClientOptions options)
    {
        if (!SmsChannels.IsKnown(properties.Code))
        {
            // Java：Assert.notNull(channelEnum, String.format("渠道类型(%s) 为空", channelEnum))，此时 channelEnum 为 null
            throw JavaException.IllegalArgument("渠道类型(null) 为空");
        }
        string key;
        string secret;
        if (properties.Code == SmsChannels.Tencent)
        {
            // 腾讯云先断言 apiSecret，再断言 apiKey
            secret = AssertNotEmpty(properties.ApiSecret, "apiSecret 不能为空");
            key = AssertNotEmpty(properties.ApiKey, "apiKey 不能为空");
            if (SmsJava.SplitSpaceLength(JavaTrim(key)) != 2)
            {
                throw JavaException.IllegalArgument("腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]");
            }
            return new TencentSmsClient(new SmsTransport(properties, key, secret, options), SmsJava.SubBeforeLastSpace(key),
                SmsJava.SubAfterLastSpace(key));
        }
        key = AssertNotEmpty(properties.ApiKey, "apiKey 不能为空");
        secret = AssertNotEmpty(properties.ApiSecret, "apiSecret 不能为空");
        var transport = new SmsTransport(properties, key, secret, options);
        switch (properties.Code)
        {
            case SmsChannels.Aliyun:
                return new AliyunSmsClient(transport);
            case SmsChannels.Huawei:
                if (SmsJava.SplitSpaceLength(JavaTrim(key)) != 2)
                {
                    throw JavaException.IllegalArgument("华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]");
                }
                return new HuaweiSmsClient(transport, SmsJava.SubBeforeLastSpace(key), SmsJava.SubAfterLastSpace(key));
            case SmsChannels.Qiniu:
                return new QiniuSmsClient(transport);
            default:
                return new DingTalkSmsClient(transport);
        }
    }

    /// <summary>Hutool Assert.notEmpty(String, message)：null 与空串都不行。</summary>
    private static string AssertNotEmpty(string? value, string message) =>
        string.IsNullOrEmpty(value) ? throw JavaException.IllegalArgument(message) : value;

    /// <summary>String#trim：去掉首尾不大于 U+0020 的字符。</summary>
    internal static string JavaTrim(string text)
    {
        var start = 0;
        var end = text.Length;
        while (start < end && text[start] <= ' ')
        {
            start++;
        }
        while (end > start && text[end - 1] <= ' ')
        {
            end--;
        }
        return text[start..end];
    }
}

/// <summary>各客户端共用的配置、HTTP 请求与取值。</summary>
internal sealed class SmsTransport(SmsChannelProperties properties, string apiKey, string apiSecret, SmsClientOptions options)
{
    public string ApiKey { get; } = apiKey;

    public string ApiSecret { get; } = apiSecret;

    public string? Signature { get; } = properties.Signature;

    public string? CallbackUrl { get; } = properties.CallbackUrl;

    public TimeZoneInfo TimeZone { get; } = options.TimeZone;

    public DateTimeOffset Now() => options.Now?.Invoke() ?? DateTimeOffset.UtcNow;

    public string Uuid() => options.Uuid?.Invoke() ?? Guid.NewGuid().ToString();

    /// <summary>当前时间在服务时区的墙上时间（Hutool 解析「HH:mm」时补今天的日期）。</summary>
    private DateTime NowInZone() =>
        DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(Now().UtcDateTime, TimeZone), DateTimeKind.Unspecified);

    /// <summary>
    /// 发一次请求并返回响应体文本，不看状态码（同 Hutool HttpUtils#post、get）。host 是请求的 Host 头；body 为 null 表示没有请求体。
    /// </summary>
    public async Task<string> RoundTripAsync(HttpMethod method, string url, string host, IReadOnlyList<(string Name, string Value)> headers,
        string? body, CancellationToken cancellationToken)
    {
        var target = options.RewriteUrl?.Invoke(url) ?? url;
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(options.Timeout ?? SmsClients.DefaultTimeout);
        HttpResponseMessage response;
        try
        {
            using var request = new HttpRequestMessage(method, new Uri(target, UriKind.Absolute));
            request.Headers.Host = host;
            HttpContent? content = body is null ? null : new ByteArrayContent(Encoding.UTF8.GetBytes(body));
            foreach (var (name, value) in headers)
            {
                // Host 头由 request.Headers.Host 发送（JDK 的 HttpURLConnection 同样忽略显式设置的 Host 头）
                if (string.Equals(name, "host", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }
                if (string.Equals(name, "Content-Type", StringComparison.OrdinalIgnoreCase))
                {
                    content ??= new ByteArrayContent([]);
                    content.Headers.TryAddWithoutValidation(name, value);
                    continue;
                }
                request.Headers.TryAddWithoutValidation(name, value);
            }
            request.Content = content;
            var client = options.HttpClient ?? SmsClients.DefaultHttpClient;
            response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token).ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is HttpRequestException or OperationCanceledException or TimeoutException
                                              or UriFormatException or InvalidOperationException)
        {
            throw ClassifyTransport(exception, cancellationToken);
        }
        using (response)
        {
            try
            {
                var stream = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
                await using (stream.ConfigureAwait(false))
                {
                    using var buffer = new MemoryStream();
                    var chunk = new byte[81920];
                    while (true)
                    {
                        var read = await stream.ReadAsync(chunk, timeout.Token).ConfigureAwait(false);
                        if (read == 0)
                        {
                            break;
                        }
                        if (buffer.Length + read > SmsClients.MaxResponseBytes)
                        {
                            throw new SmsChannelException("读取短信渠道响应失败");
                        }
                        await buffer.WriteAsync(chunk.AsMemory(0, read), timeout.Token).ConfigureAwait(false);
                    }
                    return Encoding.UTF8.GetString(buffer.GetBuffer(), 0, (int)buffer.Length);
                }
            }
            catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
            {
                throw new SmsChannelException("请求短信渠道超时", timeout: true);
            }
            catch (Exception exception) when (exception is not SmsChannelException)
            {
                throw new SmsChannelException("读取短信渠道响应失败");
            }
        }
    }

    private static SmsChannelException ClassifyTransport(Exception exception, CancellationToken cancellationToken)
    {
        for (var current = exception; current is not null; current = current.InnerException)
        {
            if (current is TimeoutException)
            {
                return new SmsChannelException("请求短信渠道超时", timeout: true);
            }
        }
        if (exception is OperationCanceledException)
        {
            // 调用方取消（服务停止）不算渠道超时
            return cancellationToken.IsCancellationRequested
                ? new SmsChannelException("请求短信渠道失败")
                : new SmsChannelException("请求短信渠道超时", timeout: true);
        }
        if (exception is HttpRequestException
            {
                HttpRequestError: HttpRequestError.ConnectionError or HttpRequestError.NameResolutionError
            or HttpRequestError.SecureConnectionError or HttpRequestError.ProxyTunnelError
            })
        {
            return new SmsChannelException("连接短信渠道失败");
        }
        return new SmsChannelException("请求短信渠道失败");
    }

    /// <summary>RoundTrip 之后按 JSONUtil.parseObj 解析。</summary>
    public async Task<HutoolValue> RequestObjectAsync(HttpMethod method, string url, string host,
        IReadOnlyList<(string Name, string Value)> headers, string? body, CancellationToken cancellationToken)
    {
        var text = await RoundTripAsync(method, url, host, headers, body, cancellationToken).ConfigureAwait(false);
        try
        {
            return HutoolValue.Parse(text, asArray: false);
        }
        catch (JavaException)
        {
            throw SmsChannelException.NotJson();
        }
    }

    /// <summary>取对象某个键的 getLocalDateTime(key, null)。</summary>
    public DateTime? ReceiveTime(HutoolValue item, string key) => item.LocalDateTimeOf(key, TimeZone, NowInZone());

    /// <summary>把 UTC 的墙上时间原样当作服务时区的墙上时间（Java LocalDateTime 没有时区）。</summary>
    public static DateTime PlaceWallClock(DateTime utc) => DateTime.SpecifyKind(utc, DateTimeKind.Unspecified);

    /// <summary>UTC 的秒数换成服务时区的墙上时间（LocalDateTimeUtils.ofEpochSecond）。</summary>
    public DateTime FromEpochSecond(long seconds)
    {
        // Instant 的范围（年份 ±1000000000）
        if (seconds is < -31557014167219200 or > 31556889864403199)
        {
            throw new JavaException("DateTimeException", "Instant exceeds minimum or maximum instant");
        }
        try
        {
            var utc = DateTimeOffset.FromUnixTimeSeconds(seconds).UtcDateTime;
            return DateTime.SpecifyKind(TimeZoneInfo.ConvertTimeFromUtc(utc, TimeZone), DateTimeKind.Unspecified);
        }
        catch (ArgumentException)
        {
            // Java 能表示、.NET 表示不了的年份（1 年之前、9999 年之后）
            throw new JavaException("DateTimeException", "Instant exceeds minimum or maximum instant");
        }
    }

    // ---------- 公共工具 ----------

    public static string Sha256Hex(string text) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));

    public static byte[] HmacSha256(byte[] key, string text) => HMACSHA256.HashData(key, Encoding.UTF8.GetBytes(text));

    public static string UtcFormat(DateTimeOffset time, string format) => time.UtcDateTime.ToString(format, CultureInfo.InvariantCulture);

    /// <summary>yudao JsonUtils.toJsonString(LinkedHashMap)：按条目顺序写，值按 Jackson 的写法。</summary>
    public static string JacksonObjectJson(IReadOnlyList<SmsParam> entries)
    {
        var builder = new StringBuilder("{");
        for (var i = 0; i < entries.Count; i++)
        {
            if (i > 0)
            {
                builder.Append(',');
            }
            JavaJsonText.Write(builder, entries[i].Key);
            builder.Append(':').Append(entries[i].Value.ToJson());
        }
        return builder.Append('}').ToString();
    }

    /// <summary>JSONUtil.parseArray(text) 并把每个元素强转为 JSONObject（阿里云、腾讯云回调）。</summary>
    public static List<HutoolValue> ParseItemArray(string text)
    {
        var array = HutoolValue.Parse(text, asArray: true);
        return array.Items.Select(CastItem).ToList();
    }

    /// <summary>回调数组元素强转 JSONObject，不是对象时抛 ClassCastException。</summary>
    public static HutoolValue CastItem(HutoolValue item) =>
        item.Kind == HutoolKind.Object ? item : throw JavaException.ClassCast(item.JavaClassName);
}

// ========== 阿里云 ==========

internal sealed class AliyunSmsClient(SmsTransport transport) : ISmsClient
{
    private const string Url = "https://dysmsapi.aliyuncs.com";
    private const string Host = "dysmsapi.aliyuncs.com";
    private const string Version = "2017-05-25";

    public async Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken)
    {
        if (transport.Signature is null || HutoolValue.HutoolTrim(transport.Signature).Length == 0)
        {
            throw JavaException.IllegalArgument("短信签名不能为空");
        }
        var response = await RequestAsync("SendSms",
        [
            ("PhoneNumbers", mobile),
            ("SignName", transport.Signature),
            ("TemplateCode", apiTemplateId),
            ("TemplateParam", SmsTransport.JacksonObjectJson(SmsJava.LinkedMapEntries(parameters))),
            ("OutId", logId.ToString(CultureInfo.InvariantCulture)),
        ], cancellationToken).ConfigureAwait(false);
        var code = response.StrOf("Code");
        return new SmsSendResult(code == "OK", code, response.StrOf("Message"), response.StrOf("RequestId"), response.StrOf("BizId"));
    }

    public IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text) =>
        SmsTransport.ParseItemArray(text).Select(item => new SmsReceiveResult(
            item.BoolOf("success"),
            item.StrOf("err_code"),
            item.StrOf("err_msg"),
            item.StrOf("phone_number"),
            transport.ReceiveTime(item, "report_time"),
            item.StrOf("biz_id"),
            item.LongOf("out_id"))).ToList();

    public async Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken)
    {
        var response = await RequestAsync("GetSmsTemplate", [("TemplateCode", apiTemplateId)], cancellationToken).ConfigureAwait(false);
        if (response.StrOf("Code") != "OK")
        {
            return null;
        }
        var status = response.Get("TemplateStatus")?.Integer()
                     ?? throw JavaException.NullPointer("Cannot invoke \"java.lang.Integer.intValue()\" because \"templateStatus\" is null");
        var audit = status switch
        {
            0 => SmsChannels.AuditChecking,
            1 => SmsChannels.AuditSuccess,
            2 => SmsChannels.AuditFail,
            _ => throw JavaException.IllegalArgument($"未知审核状态({status.ToString(CultureInfo.InvariantCulture)})"),
        };
        return new SmsTemplateResult(response.StrOf("TemplateCode"), response.StrOf("TemplateContent"), audit, response.StrOf("Reason"));
    }

    /// <summary>AliyunSmsClient#request（ACS3-HMAC-SHA256）。</summary>
    private Task<HutoolValue> RequestAsync(string apiName, List<(string Name, string Value)> query, CancellationToken cancellationToken)
    {
        query.Sort((left, right) => string.CompareOrdinal(left.Name, right.Name));
        var queryString = string.Join("&", query.Select(param => SmsJava.PercentCode(param.Name) + "=" + SmsJava.PercentCode(param.Value)));

        // 空请求体，短信 API 是 RPC 接口，参数都在 query 里
        var hashedPayload = SmsTransport.Sha256Hex("");
        // TreeMap 的键顺序：host、x-acs-action、x-acs-content-sha256、x-acs-date、x-acs-signature-nonce、x-acs-version
        var headers = new List<(string Name, string Value)>
        {
            ("host", Host),
            ("x-acs-action", apiName),
            ("x-acs-content-sha256", hashedPayload),
            ("x-acs-date", SmsTransport.UtcFormat(transport.Now(), "yyyy-MM-dd'T'HH:mm:ss'Z'")),
            ("x-acs-signature-nonce", transport.Uuid()),
            ("x-acs-version", Version),
        };
        var canonicalHeaders = new StringBuilder();
        foreach (var (name, value) in headers)
        {
            canonicalHeaders.Append(name).Append(':').Append(SmsClients.JavaTrim(value)).Append('\n');
        }
        var signed = string.Join(";", headers.Select(header => header.Name));
        var canonicalRequest = "POST\n/\n" + queryString + "\n" + canonicalHeaders + "\n" + signed + "\n" + hashedPayload;
        var stringToSign = "ACS3-HMAC-SHA256\n" + SmsTransport.Sha256Hex(canonicalRequest);
        var signature = Convert.ToHexStringLower(SmsTransport.HmacSha256(Encoding.UTF8.GetBytes(transport.ApiSecret), stringToSign));
        headers.Add(("Authorization", "ACS3-HMAC-SHA256 Credential=" + transport.ApiKey + ", SignedHeaders=" + signed + ", Signature=" + signature));
        // Hutool 的 POST 默认表单类型
        headers.Add(("Content-Type", "application/x-www-form-urlencoded;charset=UTF-8"));
        return transport.RequestObjectAsync(HttpMethod.Post, Url + "?" + queryString, Host, headers, "", cancellationToken);
    }
}

// ========== 腾讯云 ==========

internal sealed class TencentSmsClient(SmsTransport transport, string secretId, string sdkAppId) : ISmsClient
{
    private const string Host = "sms.tencentcloudapi.com";
    private const string Version = "2021-01-11";
    private const string Region = "ap-guangzhou";

    internal string SecretId => secretId;

    internal string SdkAppId => sdkAppId;

    public async Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken)
    {
        // TreeMap 的键顺序；SignName 为 null 时 Hutool 不写该键
        var body = new StringBuilder("{\"PhoneNumberSet\":[");
        HutoolValue.Quote(body, mobile);
        body.Append(']');
        if (transport.Signature is not null)
        {
            body.Append(",\"SignName\":");
            HutoolValue.Quote(body, transport.Signature);
        }
        body.Append(",\"SmsSdkAppId\":");
        HutoolValue.Quote(body, sdkAppId);
        body.Append(",\"TemplateId\":");
        HutoolValue.Quote(body, apiTemplateId);
        body.Append(",\"TemplateParamSet\":[");
        for (var i = 0; i < parameters.Count; i++)
        {
            if (i > 0)
            {
                body.Append(',');
            }
            HutoolValue.Quote(body, parameters[i].Value.ToJavaString());
        }
        body.Append("]}");
        var response = await RequestAsync("SendSms", body.ToString(), cancellationToken).ConfigureAwait(false);

        var responseResult = response.ObjectOf("Response")
                             ?? throw JavaException.NullPointer(
                                 "Cannot invoke \"cn.hutool.json.JSONObject.getJSONObject(String)\" because \"responseResult\" is null");
        var failure = responseResult.ObjectOf("Error");
        if (failure is not null)
        {
            return new SmsSendResult(false, failure.StrOf("Code"), failure.StrOf("Message"), responseResult.StrOf("RequestId"));
        }
        var statuses = responseResult.ArrayOf("SendStatusSet")
                       ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONArray.getJSONObject(int)\" because the return value of "
                                                          + "\"cn.hutool.json.JSONObject.getJSONArray(String)\" is null");
        var sendResult = statuses.ObjectAt(0)
                         ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONObject.getStr(Object)\" because \"sendResult\" is null");
        return new SmsSendResult(sendResult.StrOf("Code") == "Ok", ApiMsg: sendResult.StrOf("Message"),
            ApiRequestId: responseResult.StrOf("RequestId"), SerialNo: sendResult.StrOf("SerialNo"));
    }

    public IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text) =>
        SmsTransport.ParseItemArray(text).Select(item => new SmsReceiveResult(
            item.StrOf("report_status") == "SUCCESS",
            item.StrOf("errmsg"),
            item.StrOf("description"),
            item.StrOf("mobile"),
            transport.ReceiveTime(item, "user_receive_time"),
            item.StrOf("sid"),
            null)).ToList();

    public async Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken)
    {
        // Integer.valueOf(apiTemplateId) 先于请求执行
        var templateId = SmsJava.ParseInteger(apiTemplateId, 32);
        var body = "{\"International\":0,\"TemplateIdSet\":[" + templateId.ToString(CultureInfo.InvariantCulture) + "]}";
        var response = await RequestAsync("DescribeSmsTemplateList", body, cancellationToken).ConfigureAwait(false);

        var responseResult = response.ObjectOf("Response")
                             ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONObject.getJSONArray(String)\" because the return "
                                                                + "value of \"cn.hutool.json.JSONObject.getJSONObject(String)\" is null");
        var statuses = responseResult.ArrayOf("DescribeTemplateStatusSet")
                       ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONArray.getJSONObject(int)\" because the return value of "
                                                          + "\"cn.hutool.json.JSONObject.getJSONArray(String)\" is null");
        var statusResult = statuses.ObjectAt(0)
                           ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONObject.get(Object)\" because \"statusResult\" is null");
        // 按 Java 的求值顺序：TemplateContent、StatusCode、ReviewReply
        var content = RequiredText(statusResult, "TemplateContent");
        var code = statusResult.Get("StatusCode")?.Integer()
                   ?? throw JavaException.NullPointer("Cannot invoke \"java.lang.Integer.intValue()\" because the return value of "
                                                      + "\"cn.hutool.json.JSONObject.getInt(Object)\" is null");
        var audit = code switch
        {
            1 => SmsChannels.AuditChecking,
            0 => SmsChannels.AuditSuccess,
            -1 => SmsChannels.AuditFail,
            _ => throw JavaException.IllegalArgument($"未知审核状态({code.ToString(CultureInfo.InvariantCulture)})"),
        };
        var reason = RequiredText(statusResult, "ReviewReply");
        return new SmsTemplateResult(apiTemplateId, content, audit, reason);
    }

    /// <summary>statusResult.get(key).toString()：缺少键抛 NullPointerException，值为 JSON null 时是 "null"。</summary>
    private static string RequiredText(HutoolValue item, string key)
    {
        var value = item.Get(key)
                    ?? throw JavaException.NullPointer("Cannot invoke \"Object.toString()\" because the return value of "
                                                       + "\"cn.hutool.json.JSONObject.get(Object)\" is null");
        return value.Str() ?? "null";
    }

    /// <summary>TencentSmsClient#request（TC3-HMAC-SHA256）。</summary>
    private Task<HutoolValue> RequestAsync(string action, string payload, CancellationToken cancellationToken)
    {
        var now = transport.Now();
        var date = SmsTransport.UtcFormat(now, "yyyy-MM-dd");
        var timestamp = now.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture);
        var canonicalHeaders = "content-type:application/json; charset=utf-8\nhost:" + Host + "\nx-tc-action:" + action.ToLowerInvariant() + "\n";
        const string signedHeaders = "content-type;host;x-tc-action";
        var canonicalRequest = "POST\n/\n\n" + canonicalHeaders + "\n" + signedHeaders + "\n" + SmsTransport.Sha256Hex(payload);
        var credentialScope = date + "/sms/tc3_request";
        var stringToSign = "TC3-HMAC-SHA256\n" + timestamp + "\n" + credentialScope + "\n" + SmsTransport.Sha256Hex(canonicalRequest);
        var secretDate = SmsTransport.HmacSha256(Encoding.UTF8.GetBytes("TC3" + transport.ApiSecret), date);
        var secretService = SmsTransport.HmacSha256(secretDate, "sms");
        var secretSigning = SmsTransport.HmacSha256(secretService, "tc3_request");
        var signature = Convert.ToHexStringLower(SmsTransport.HmacSha256(secretSigning, stringToSign));
        (string, string)[] headers =
        [
            ("Content-Type", "application/json; charset=utf-8"),
            ("X-TC-Action", action),
            ("X-TC-Timestamp", timestamp),
            ("X-TC-Version", Version),
            ("X-TC-Region", Region),
            ("Authorization", "TC3-HMAC-SHA256 Credential=" + secretId + "/" + credentialScope + ", SignedHeaders=" + signedHeaders + ", Signature="
                              + signature),
        ];
        return transport.RequestObjectAsync(HttpMethod.Post, "https://" + Host, Host, headers, payload, cancellationToken);
    }
}

// ========== 华为云 ==========

internal sealed class HuaweiSmsClient(SmsTransport transport, string accessKey, string sender) : ISmsClient
{
    private const string Url = "https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1";
    private const string Host = "smsapi.cn-north-4.myhuaweicloud.com:443";
    private const string SignedHeader = "content-type;host;x-sdk-date";

    internal string AccessKey => accessKey;

    internal string Sender => sender;

    public async Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken)
    {
        var paras = new StringBuilder("[");
        for (var i = 0; i < parameters.Count; i++)
        {
            if (i > 0)
            {
                paras.Append(',');
            }
            JavaJsonText.Write(paras, parameters[i].Value.ToJavaString());
        }
        paras.Append(']');
        var body = new StringBuilder();
        AppendToBody(body, "from=", sender);
        AppendToBody(body, "&to=", mobile);
        AppendToBody(body, "&templateId=", apiTemplateId);
        AppendToBody(body, "&templateParas=", paras.ToString());
        AppendToBody(body, "&statusCallback=", transport.CallbackUrl);
        AppendToBody(body, "&extend=", logId.ToString(CultureInfo.InvariantCulture));
        var response = await RequestAsync("/sms/batchSendSms/v1/", body.ToString(), cancellationToken).ConfigureAwait(false);

        var result = response.Get("result");
        if (result is null)
        {
            // 例如说：密钥不正确
            return new SmsSendResult(false, response.StrOf("code"), response.StrOf("description"));
        }
        var results = result.AsArray()
                      ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONArray.getJSONObject(int)\" because the return value of "
                                                         + "\"cn.hutool.json.JSONObject.getJSONArray(String)\" is null");
        var sendResult = results.ObjectAt(0)
                         ?? throw JavaException.NullPointer("Cannot invoke \"cn.hutool.json.JSONObject.getStr(Object)\" because \"sendResult\" is null");
        return new SmsSendResult(response.StrOf("code") == "000000", sendResult.StrOf("status"), SerialNo: sendResult.StrOf("smsMsgId"));
    }

    /// <summary>HuaweiSmsClient#appendToBody：值为 null 或空串时整段（含前面的 &amp;）都不写。</summary>
    private static void AppendToBody(StringBuilder body, string key, string? value)
    {
        if (!string.IsNullOrEmpty(value))
        {
            body.Append(key).Append(StringUtils.UrlEncode(value));
        }
    }

    /// <summary>HuaweiSmsClient#request（SDK-HMAC-SHA256）。签名用的 uri 末尾带 <c>/</c>，实际请求的地址不带（Java 现状）。</summary>
    private Task<HutoolValue> RequestAsync(string uri, string requestBody, CancellationToken cancellationToken)
    {
        var sdkDate = SmsTransport.UtcFormat(transport.Now(), "yyyyMMdd'T'HHmmss'Z'");
        var canonicalHeaders = "content-type:application/x-www-form-urlencoded\nhost:" + Host + "\nx-sdk-date:" + sdkDate + "\n";
        var canonicalRequest = "POST\n" + uri + "\n\n" + canonicalHeaders + "\n" + SignedHeader + "\n" + SmsTransport.Sha256Hex(requestBody);
        var stringToSign = "SDK-HMAC-SHA256\n" + sdkDate + "\n" + SmsTransport.Sha256Hex(canonicalRequest);
        var signature = Convert.ToHexStringLower(SmsTransport.HmacSha256(Encoding.UTF8.GetBytes(transport.ApiSecret), stringToSign));
        (string, string)[] headers =
        [
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("X-Sdk-Date", sdkDate),
            ("Authorization", "SDK-HMAC-SHA256 Access=" + accessKey + ", SignedHeaders=" + SignedHeader + ", Signature=" + signature),
        ];
        return transport.RequestObjectAsync(HttpMethod.Post, Url, Host, headers, requestBody, cancellationToken);
    }

    public IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text)
    {
        var parameters = SmsJava.DecodeParamMap(text);
        var status = parameters.GetValueOrDefault("status");
        // 按 Java 的求值顺序：updateTime（Instant.parse）先于 extend（Long.valueOf）
        var updateTime = SmsJava.ParseInstantUtc(parameters.GetValueOrDefault("updateTime"));
        var logId = SmsJava.ParseInteger(parameters.GetValueOrDefault("extend"), 64);
        return
        [
            new SmsReceiveResult(status == "DELIVRD", status, parameters.GetValueOrDefault("statusDesc"), parameters.GetValueOrDefault("to"),
                SmsTransport.PlaceWallClock(updateTime), parameters.GetValueOrDefault("smsMsgId"), logId),
        ];
    }

    /// <summary>华为的模板查询与发送是两套密钥，Java 不请求渠道，只校验「模板编号 sender」的格式。</summary>
    public Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken)
    {
        if (SmsJava.SplitSpaceLength(apiTemplateId) != 2)
        {
            throw JavaException.IllegalArgument("格式不正确，需要满足：apiTemplateId sender");
        }
        return Task.FromResult<SmsTemplateResult?>(new SmsTemplateResult(apiTemplateId, null, SmsChannels.AuditSuccess, null));
    }
}

// ========== 七牛云 ==========

internal sealed class QiniuSmsClient(SmsTransport transport) : ISmsClient
{
    private const string Host = "sms.qiniuapi.com";
    private const string Url = "https://" + Host;

    public async Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken)
    {
        var body = SendBody(apiTemplateId, mobile, logId, parameters);
        var response = await RequestAsync(HttpMethod.Post, "/v1/message/single", body, cancellationToken).ConfigureAwait(false);
        var failure = response.StrOf("error");
        if (!string.IsNullOrEmpty(failure))
        {
            return new SmsSendResult(false, failure, response.StrOf("message"), response.StrOf("request_id"));
        }
        return new SmsSendResult(response.ContainsKey("message_id"), SerialNo: response.StrOf("message_id"));
    }

    /// <summary>
    /// 七牛发送请求的 JSON（Hutool JSONUtil.toJsonStr(LinkedHashMap)）。parameters 是 CollStreamUtil.toMap 得到的 HashMap，Hutool 按它的
    /// 遍历顺序写出，值为 null 的键不写。
    /// </summary>
    internal static string SendBody(string apiTemplateId, string mobile, long logId, IReadOnlyList<SmsParam> parameters)
    {
        var body = new StringBuilder("{\"template_id\":");
        HutoolValue.Quote(body, apiTemplateId);
        body.Append(",\"mobile\":");
        HutoolValue.Quote(body, mobile);
        body.Append(",\"parameters\":{");
        var first = true;
        foreach (var entry in SmsJava.HashMapEntries(parameters))
        {
            var value = HutoolValue.FromJava(entry.Value);
            if (value.Kind == HutoolKind.Null)
            {
                continue;
            }
            if (!first)
            {
                body.Append(',');
            }
            first = false;
            HutoolValue.Quote(body, entry.Key);
            body.Append(':');
            value.WriteHutool(body, ignoreNull: true);
        }
        body.Append("},\"seq\":");
        HutoolValue.Quote(body, logId.ToString(CultureInfo.InvariantCulture));
        return body.Append('}').ToString();
    }

    public async Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken)
    {
        var response = await RequestAsync(HttpMethod.Get, "/v1/template/" + apiTemplateId, null, cancellationToken).ConfigureAwait(false);
        var id = response.StrOf("id");
        var content = response.StrOf("template");
        var audit = ConvertAuditStatus(response.StrOf("audit_status"));
        return new SmsTemplateResult(id, content, audit, response.StrOf("reject_reason"));
    }

    /// <summary>
    /// QiniuSmsClient#convertSmsTemplateAuditStatus。未知状态的文案沿用 Java 里的 String.format("未知审核状态(%str)", status)：
    /// <c>%s</c> 之后多出字面量 "tr"。
    /// </summary>
    private static int ConvertAuditStatus(string? status) => status switch
    {
        null => throw JavaException.NullPointer("Cannot invoke \"String.hashCode()\" because \"<local2>\" is null"),
        "passed" => SmsChannels.AuditSuccess,
        "reviewing" => SmsChannels.AuditChecking,
        "rejected" => SmsChannels.AuditFail,
        _ => throw JavaException.IllegalArgument("未知审核状态(" + status + "tr)"),
    };

    /// <summary>QiniuSmsClient#request：body 为 null 表示没有请求体（GET）。</summary>
    private Task<HutoolValue> RequestAsync(HttpMethod method, string path, string? body, CancellationToken cancellationToken)
    {
        var signDate = SmsTransport.UtcFormat(transport.Now(), "yyyyMMdd'T'HHmmss'Z'");
        (string, string)[] headers =
        [
            ("HOST", Host),
            ("Authorization", Sign(method.Method, path, body ?? "", signDate)),
            ("Content-Type", "application/json"),
            ("X-Qiniu-Date", signDate),
        ];
        return transport.RequestObjectAsync(method, Url + path, Host, headers, body, cancellationToken);
    }

    /// <summary>QiniuSmsClient#getSignature：HMAC-SHA1 的 URL 安全 Base64（Hutool digestBase64(data, true) 不带填充）。</summary>
    private string Sign(string method, string path, string body, string signDate)
    {
        var data = method.ToUpperInvariant() + " " + path + "\nHost: " + Host + "\nContent-Type: application/json\nX-Qiniu-Date: " + signDate + "\n\n"
                   + body;
        // 七牛的签名协议规定 HMAC-SHA1
#pragma warning disable CA5350
        var mac = HMACSHA1.HashData(Encoding.UTF8.GetBytes(transport.ApiSecret), Encoding.UTF8.GetBytes(data));
#pragma warning restore CA5350
        return "Qiniu " + transport.ApiKey + ":" + Convert.ToBase64String(mac).TrimEnd('=').Replace('+', '-').Replace('/', '_');
    }

    public IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text)
    {
        var status = HutoolValue.Parse(text, asArray: false);
        var items = status.ArrayOf("items");
        var results = new List<SmsReceiveResult>();
        if (items is null)
        {
            return results;
        }
        foreach (var element in items.Items)
        {
            var item = SmsTransport.CastItem(element);
            var state = item.StrOf("status");
            var mobile = item.StrOf("mobile");
            // LocalDateTimeUtils.ofEpochSecond(statusObj.getLong("delivrd_at"))：null 拆箱抛 NullPointerException
            var delivered = item.LongOf("delivrd_at")
                            ?? throw JavaException.NullPointer("Cannot invoke \"java.lang.Long.longValue()\" because the return value of "
                                                               + "\"cn.hutool.json.JSONObject.getLong(Object)\" is null");
            var receiveTime = transport.FromEpochSecond(delivered);
            results.Add(new SmsReceiveResult(state == "DELIVRD", null, state, mobile, receiveTime, item.StrOf("message_id"), item.LongOf("seq")));
        }
        return results;
    }
}

// ========== 钉钉（调试） ==========

internal sealed class DingTalkSmsClient(SmsTransport transport) : ISmsClient
{
    public async Task<SmsSendResult> SendSmsAsync(long logId, string mobile, string apiTemplateId, IReadOnlyList<SmsParam> parameters,
        CancellationToken cancellationToken)
    {
        // 请求地址：sign 不做 URL 编码，同 Java（String.format 直接拼接）
        var timestamp = transport.Now().ToUnixTimeMilliseconds();
        var signData = SmsTransport.HmacSha256(Encoding.UTF8.GetBytes(transport.ApiSecret),
            timestamp.ToString(CultureInfo.InvariantCulture) + "\n" + transport.ApiSecret);
        var sign = Convert.ToBase64String(signData);
        var url = "https://oapi.dingtalk.com/robot/send?access_token=" + transport.ApiKey + "&timestamp="
                  + timestamp.ToString(CultureInfo.InvariantCulture) + "&sign=" + sign;

        // 内容：模板参数是 LinkedHashMap#toString
        var pairs = SmsJava.LinkedMapEntries(parameters).Select(entry => entry.Key + "=" + entry.Value.ToJavaString());
        var content = "【模拟短信】\n手机号：" + mobile + "\n短信日志编号：" + logId.ToString(CultureInfo.InvariantCulture) + "\n模板参数：{"
                      + string.Join(", ", pairs) + "}";
        // 请求体是 java.util.HashMap，Jackson 按它的遍历顺序写出
        var root = SmsJava.HashMapOrder<string>(
        [
            ("msgtype", "\"text\""),
            ("text", "{\"content\":" + JavaJsonText.Quote(content) + "}"),
        ]);
        var body = "{" + string.Join(",", root.Select(entry => JavaJsonText.Quote(entry.Key) + ":" + entry.Value)) + "}";

        var text = await transport.RoundTripAsync(HttpMethod.Post, url, "oapi.dingtalk.com", [("Content-Type", "application/json;charset=UTF-8")], body,
            cancellationToken).ConfigureAwait(false);
        // JsonUtils.parseObject(text, Map.class)：空串为 null，其余必须是 JSON 对象（或字面量 null）
        string? errorCode = null;
        string? errorMsg = null;
        if (text.Length > 0)
        {
            JavaJsonValue response;
            try
            {
                response = JavaJsonValue.ParseFirst(text);
            }
            catch (Exception exception) when (exception is global::System.Text.Json.JsonException or InvalidOperationException or FormatException
                                                  or ArgumentException)
            {
                throw SmsChannelException.NotJson();
            }
            if (response.Kind is not (JavaJsonKind.Object or JavaJsonKind.Null))
            {
                throw SmsChannelException.NotJson();
            }
            errorCode = MapGetStr(response, "errcode");
            errorMsg = MapGetStr(response, "errorMsg");
        }
        return new SmsSendResult(errorCode == "0", errorCode, errorMsg, SerialNo: transport.Uuid());
    }

    /// <summary>Hutool MapUtil.getStr(map, key)：缺少键或值为 null 时是 null，其余是 Java 的 toString。</summary>
    private static string? MapGetStr(JavaJsonValue response, string key)
    {
        var item = response.Get(key);
        return item.IsNull ? null : item.ToJavaString();
    }

    public IReadOnlyList<SmsReceiveResult> ParseReceiveStatus(string text) =>
        throw new JavaException("UnsupportedOperationException", "模拟短信客户端，暂时无需解析回调");

    public Task<SmsTemplateResult?> GetSmsTemplateAsync(string apiTemplateId, CancellationToken cancellationToken) =>
        Task.FromResult<SmsTemplateResult?>(new SmsTemplateResult(apiTemplateId, "", SmsChannels.AuditSuccess, ""));
}
