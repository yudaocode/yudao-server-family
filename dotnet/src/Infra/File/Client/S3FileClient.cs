using System.Globalization;
using Amazon.Runtime;
using Amazon.S3;
using Amazon.S3.Model;
using Yudao.Module.Infra.File.FileType;

namespace Yudao.Module.Infra.File.Client;

/// <summary>由 S3 配置推出的地址（S3FileClient#doInit）。</summary>
internal sealed record S3Addresses(string Domain, string Endpoint, string PresignerEndpoint, string Region);

/// <summary>
/// S3FileClient 的地址与区域推导（纯函数，不访问网络）：<c>buildDomain</c>、<c>buildEndpoint</c>、<c>buildPresignerEndpoint</c>、
/// <c>resolveRegion</c>。Java 的 <c>StrUtil.format</c> 把 null 写成 <c>null</c>，这里同样。
/// </summary>
internal static class S3Plan
{
    public const string EndpointQiniu = "qiniucs.com";
    public const string EndpointAliyun = "aliyuncs.com";
    public const string EndpointTencent = "myqcloud.com";

    /// <summary>配置的区域与 endpoint 都推不出区域时的默认值。</summary>
    public const string DefaultRegion = "us-east-1";

    /// <summary>hutool HttpUtil.isHttp 或 isHttps：不区分大小写的 <c>http://</c>、<c>https://</c> 前缀。</summary>
    public static bool IsHttpUrl(string? text) =>
        text is not null && (text.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
            || text.StartsWith("https://", StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// S3FileClient#doInit 的地址部分。<paramref name="domain"/> 为空时按 <see cref="BuildDomain"/> 补全；presigner 的 endpoint 由补全后的
    /// domain 推出。区域推导失败（Java 的 StringIndexOutOfBoundsException）时抛 <see cref="InvalidOperationException"/>。
    /// </summary>
    public static S3Addresses Plan(string? endpoint, string? domain, string? bucket, string? region, bool pathStyle)
    {
        var resolvedRegion = ResolveRegion(region, endpoint);
        var fullDomain = string.IsNullOrEmpty(domain) ? BuildDomain(endpoint, bucket) : domain;
        return new S3Addresses(fullDomain, BuildEndpoint(endpoint), BuildPresignerEndpoint(endpoint, fullDomain, bucket, pathStyle),
            resolvedRegion);
    }

    /// <summary>
    /// S3FileClient#buildDomain：endpoint 已带协议（MinIO、RustFS）时为 <c>endpoint/bucket</c>，否则为 <c>https://bucket.endpoint</c>
    /// （阿里云、腾讯云、华为云）。
    /// </summary>
    public static string BuildDomain(string? endpoint, string? bucket) =>
        IsHttpUrl(endpoint) ? $"{endpoint}/{bucket ?? "null"}" : $"https://{bucket ?? "null"}.{endpoint ?? "null"}";

    /// <summary>S3FileClient#buildEndpoint：补全协议头。</summary>
    public static string BuildEndpoint(string? endpoint) => IsHttpUrl(endpoint) ? endpoint! : $"https://{endpoint ?? "null"}";

    /// <summary>
    /// S3FileClient#buildPresignerEndpoint：阿里云 OSS、七牛云的自定义域名只用于访问，签名用服务商的 endpoint；其它按 domain 去掉桶：
    /// 路径风格去掉结尾的 <c>/bucket</c>，虚拟主机风格把 <c>://bucket.</c> 换成 <c>://</c>。<paramref name="domain"/> 是补全之后的值。
    /// </summary>
    public static string BuildPresignerEndpoint(string? endpoint, string domain, string? bucket, bool pathStyle)
    {
        if (endpoint is not null
            && (endpoint.Contains(EndpointAliyun, StringComparison.Ordinal) || endpoint.Contains(EndpointQiniu, StringComparison.Ordinal)))
        {
            return BuildEndpoint(endpoint);
        }
        var bucketText = bucket ?? "null";
        if (pathStyle)
        {
            var suffix = "/" + bucketText;
            return domain.EndsWith(suffix, StringComparison.Ordinal) ? domain[..^suffix.Length] : domain;
        }
        return domain.Replace("://" + bucketText + ".", "://", StringComparison.Ordinal);
    }

    /// <summary>
    /// S3FileClient#resolveRegion：优先级为配置的区域、从 endpoint 解析的区域、默认 <c>us-east-1</c>。host 为 <c>s3.amazonaws.com</c>、
    /// <c>cos.myqcloud.com</c> 时 Java 的 <c>substring</c> 起点大于终点，抛 StringIndexOutOfBoundsException、客户端建不出来，这里同样抛
    /// <see cref="InvalidOperationException"/>；<c>oss-.aliyuncs.com</c> 起点等于终点，得到空串后取默认值。
    /// </summary>
    public static string ResolveRegion(string? region, string? endpoint)
    {
        if (!string.IsNullOrEmpty(region))
        {
            return region;
        }
        if (string.IsNullOrEmpty(endpoint))
        {
            return DefaultRegion;
        }
        var host = endpoint;
        if (IsHttpUrl(endpoint))
        {
            host = HostOf(endpoint);
        }
        if (string.IsNullOrEmpty(host))
        {
            return DefaultRegion;
        }
        // AWS：s3.{region}.amazonaws.com，s3-accelerate 等其它前缀用默认值
        if (host.Contains("amazonaws.com", StringComparison.Ordinal))
        {
            if (host.StartsWith("s3.", StringComparison.Ordinal) && host.Contains(".amazonaws.com", StringComparison.Ordinal))
            {
                var part = RegionBetween(host, 3, ".amazonaws.com");
                if (part is { Length: > 0 } && part != "accelerate")
                {
                    return part;
                }
            }
            return DefaultRegion;
        }
        // 阿里云 OSS：oss-{region}.aliyuncs.com；腾讯云 COS：cos.{region}.myqcloud.com
        foreach (var (domain, prefix) in new[] { (EndpointAliyun, "oss-"), (EndpointTencent, "cos.") })
        {
            if (host.Contains(domain, StringComparison.Ordinal) && host.StartsWith(prefix, StringComparison.Ordinal))
            {
                var part = RegionBetween(host, prefix.Length, "." + domain);
                if (part is { Length: > 0 })
                {
                    return part;
                }
            }
        }
        // MinIO、RustFS、七牛云等
        return DefaultRegion;
    }

    /// <summary>
    /// Java <c>URI.create(endpoint).getHost()</c>：不能解析为合法 URI 或主机名不合规（含下划线等）时为 null（取默认区域）。
    /// 不改大小写，所以 <c>S3.US-WEST-2.amazonaws.com</c> 与 Java 一样推不出区域。
    /// </summary>
    internal static string? HostOf(string endpoint)
    {
        if (!Uri.TryCreate(endpoint, UriKind.Absolute, out _))
        {
            return null;
        }
        var authority = endpoint[(endpoint.IndexOf("://", StringComparison.Ordinal) + 3)..];
        var end = authority.IndexOfAny(['/', '?', '#']);
        if (end >= 0)
        {
            authority = authority[..end];
        }
        var at = authority.LastIndexOf('@');
        if (at >= 0)
        {
            authority = authority[(at + 1)..];
        }
        if (authority.StartsWith('['))
        {
            var close = authority.IndexOf(']', StringComparison.Ordinal);
            return close < 0 ? null : authority[..(close + 1)];
        }
        var colon = authority.IndexOf(':', StringComparison.Ordinal);
        var host = colon >= 0 ? authority[..colon] : authority;
        return host.Length > 0 && host.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '-') ? host : null;
    }

    /// <summary>host 从 begin 到 marker 第一次出现之前的部分；没有 marker 时为 null（Java 先判断 contains）；起点在终点之后时抛异常。</summary>
    private static string? RegionBetween(string host, int begin, string marker)
    {
        var end = host.IndexOf(marker, StringComparison.Ordinal);
        if (end < 0)
        {
            return null;
        }
        if (begin > end)
        {
            throw new InvalidOperationException($"无法从 S3 endpoint 解析区域（begin {begin}, end {end}, length {host.Length}）");
        }
        return host[begin..end];
    }
}

/// <summary>
/// S3FileClient：基于 S3 协议的文件客户端（MinIO、RustFS、阿里云、腾讯云、七牛云、华为云等），库是 AWSSDK.S3。
/// <list type="bullet">
/// <item>地址、区域与 presigner 的 endpoint 照 Java（<see cref="S3Plan"/>）；presigner 与 client 是两个 SDK 客户端，presigner 的地址与
/// client 不同（阿里云、七牛云的自定义域名只用于访问）。</item>
/// <item>Java 关闭分块编码（<c>chunkedEncodingEnabled(false)</c>），这里对应关闭 <c>PutObjectRequest.UseChunkEncoding</c>，并把请求与响应
/// 的校验和设为 <c>WHEN_REQUIRED</c>（AWSSDK 4.x 默认 <c>WHEN_SUPPORTED</c> 会带校验和尾部头，部分 S3 兼容服务不接受），预签名地址也因此不带
/// 校验和查询参数。</item>
/// <item>上传返回 <see cref="PresignGetUrl"/>：公开访问为 <c>domain/按段编码的对象名</c>，私有访问为 24 小时的 GET 预签名地址。</item>
/// <item>读取不存在的对象时 SDK 抛 <c>NoSuchKey</c>（Java 同样不返回 null），下载接口按系统异常；删除不存在的对象照常成功。</item>
/// </list>
/// </summary>
internal sealed class S3FileClient : IFileClient, IDisposable
{
    /// <summary>S3FileClient#EXPIRATION_DEFAULT：预签名地址的默认有效期。</summary>
    private static readonly TimeSpan ExpirationDefault = TimeSpan.FromHours(24);

    /// <summary>计算 presignDomain 时本地签名用的对象名（不访问存储）。</summary>
    private const string PresignDomainKey = "presign-domain";

    /// <summary>SDK 的错误重试次数：连不上的 endpoint 不会等很久（AWSSDK 默认 4 次，Java v2 默认 3 次）。</summary>
    private const int MaxErrorRetry = 3;

    private readonly long _configId;
    private readonly string _bucket;
    private readonly string _domain;
    private readonly string _presignDomain;
    private readonly bool _publicAccess;
    private readonly Protocol _presignProtocol;
    private readonly AmazonS3Client _client;
    private readonly AmazonS3Client _presigner;

    /// <summary>
    /// S3FileClient#doInit。endpoint 不是 http、https 地址、区域推导失败或缺少 bucket、accessKey、accessSecret 时抛
    /// <see cref="InvalidOperationException"/>（读写文件的接口按系统异常返回）；构造不访问网络。
    /// </summary>
    public S3FileClient(long configId, FileClientConfig config)
    {
        _configId = configId;
        _bucket = config.Str("bucket") ?? throw new InvalidOperationException("S3 配置缺少 bucket");
        var accessKey = config.Str("accessKey") ?? throw new InvalidOperationException("S3 配置缺少 accessKey");
        var accessSecret = config.Str("accessSecret") ?? throw new InvalidOperationException("S3 配置缺少 accessSecret");
        var pathStyle = config["enablePathStyleAccess"] is true;
        // 只有显式的 false 才是私有访问；null 按公开（老版本兼容，BooleanUtil.isFalse）
        _publicAccess = config["enablePublicAccess"] is not false;
        var plan = S3Plan.Plan(config.Str("endpoint"), config.Str("domain"), _bucket, config.Str("region"), pathStyle);
        _domain = plan.Domain;
        ValidateEndpoint(plan.Endpoint);
        ValidateEndpoint(plan.PresignerEndpoint);
        _presignProtocol = plan.PresignerEndpoint.StartsWith("http://", StringComparison.OrdinalIgnoreCase) ? Protocol.HTTP : Protocol.HTTPS;
        var credentials = new BasicAWSCredentials(accessKey, accessSecret);
        _client = new AmazonS3Client(credentials, NewConfig(plan.Endpoint, plan.Region, pathStyle));
        _presigner = new AmazonS3Client(credentials, NewConfig(plan.PresignerEndpoint, plan.Region, pathStyle));
        try
        {
            var signed = Presign(HttpVerb.GET, PresignDomainKey, ExpirationDefault, scriptable: false);
            var withoutQuery = FilePaths.RemoveUrlPathQueryAndFragment(signed);
            _presignDomain = withoutQuery.EndsWith("/" + PresignDomainKey, StringComparison.Ordinal)
                ? withoutQuery[..^(PresignDomainKey.Length + 1)]
                : withoutQuery;
        }
        catch
        {
            Dispose();
            throw;
        }
    }

    public long Id => _configId;

    /// <summary>释放两个 SDK 客户端；SDK 的 HTTP 连接池在进程内按配置共享，正在进行的请求不受影响。</summary>
    public void Dispose()
    {
        _client.Dispose();
        _presigner.Dispose();
    }

    private static void ValidateEndpoint(string endpoint)
    {
        if (!Uri.TryCreate(endpoint, UriKind.Absolute, out var uri)
            || (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps)
            || uri.Host.Length == 0)
        {
            // 不带原地址：endpoint 里可能有用户信息
            throw new InvalidOperationException("S3 endpoint 必须是 http 或 https 地址");
        }
    }

    private static AmazonS3Config NewConfig(string endpoint, string region, bool pathStyle) => new()
    {
        ServiceURL = endpoint,
        AuthenticationRegion = region,
        ForcePathStyle = pathStyle,
        RequestChecksumCalculation = RequestChecksumCalculation.WHEN_REQUIRED,
        ResponseChecksumValidation = ResponseChecksumValidation.WHEN_REQUIRED,
        MaxErrorRetry = MaxErrorRetry,
        HttpClientFactory = EnvironmentProxyHttpClientFactory.Instance,
    };

    /// <summary>
    /// S3FileClient#upload：可携带脚本的类型（SVG、HTML、XML）加 <c>Content-Disposition: attachment</c>，直链打开时按附件下载。
    /// 已关闭分块编码，SDK 要先读一遍请求体算签名再读一遍发送，所以不可回退的流先写到本机临时文件（不把整个文件读入内存），可回退的流
    /// 直接上传。
    /// </summary>
    public async Task<string> UploadAsync(Stream content, string path, string type, long? operatorId, CancellationToken cancellationToken)
    {
        FileStream? temp = null;
        try
        {
            var source = content;
            if (!content.CanSeek)
            {
                temp = new FileStream(Path.Combine(Path.GetTempPath(), "yudao-s3-" + Guid.NewGuid().ToString("N")), FileMode.CreateNew,
                    FileAccess.ReadWrite, FileShare.None, 81920, FileOptions.DeleteOnClose | FileOptions.Asynchronous);
                await content.CopyToAsync(temp, cancellationToken).ConfigureAwait(false);
                temp.Position = 0;
                source = temp;
            }
            var request = new PutObjectRequest
            {
                BucketName = _bucket,
                Key = path,
                InputStream = source,
                AutoCloseStream = false,
                ContentType = type,
                UseChunkEncoding = false,
            };
            if (FileTypeUtils.IsScriptable(type))
            {
                request.Headers.ContentDisposition = "attachment";
            }
            await _client.PutObjectAsync(request, cancellationToken).ConfigureAwait(false);
        }
        finally
        {
            if (temp is not null)
            {
                await temp.DisposeAsync().ConfigureAwait(false);
            }
        }
        return PresignGetUrl(path, null);
    }

    /// <summary>S3FileClient#delete：S3 的删除对不存在的对象同样成功。</summary>
    public async Task DeleteAsync(string path, CancellationToken cancellationToken) =>
        await _client.DeleteObjectAsync(new DeleteObjectRequest { BucketName = _bucket, Key = path }, cancellationToken).ConfigureAwait(false);

    /// <summary>
    /// S3FileClient#getStream：对象不存在时 SDK 抛 NoSuchKey（不返回 null），所以这里同样抛出，下载接口按系统异常处理，不是 404。
    /// 关闭返回的流时释放 HTTP 连接。
    /// </summary>
    public async Task<Stream?> OpenAsync(string path, CancellationToken cancellationToken)
    {
        var response = await _client.GetObjectAsync(new GetObjectRequest { BucketName = _bucket, Key = path }, cancellationToken)
            .ConfigureAwait(false);
        return new OwnedStream(response.ResponseStream, response);
    }

    /// <summary>S3FileClient#presignPutUrl：PUT 预签名，24 小时。</summary>
    public string PresignPutUrl(string path) => Presign(HttpVerb.PUT, path, ExpirationDefault, scriptable: false);

    /// <summary>
    /// S3FileClient#presignGetUrl：公开访问返回 <c>domain/按段编码的对象名</c>，不签名；私有访问返回 GET 预签名地址，有效期默认 24 小时，
    /// 对象名的扩展名是 SVG、HTML、XML 等可携带脚本的类型时带 <c>response-content-disposition=attachment</c>。
    /// </summary>
    public string PresignGetUrl(string url, int? expirationSeconds)
    {
        var path = ObjectName(url);
        if (_publicAccess)
        {
            return _domain + "/" + FilePaths.EncodeUrlPath(path);
        }
        var expiration = expirationSeconds is { } seconds ? TimeSpan.FromSeconds(seconds) : ExpirationDefault;
        return Presign(HttpVerb.GET, path, expiration, FileTypeUtils.IsScriptable(FileTypeUtils.GetMimeTypeByName(path)));
    }

    /// <summary>
    /// S3FileClient#presignGetUrl 的第 1 步：以 domain、presignDomain 加 <c>/</c> 开头的完整地址去掉域名、查询串与片段，再按 URL 路径解码
    /// （<c>+</c> 保持字面）还原对象名；其它输入按已经是未编码的对象名。
    /// </summary>
    internal string ObjectName(string url)
    {
        string? urlDomain = null;
        if (url.StartsWith(_domain + "/", StringComparison.Ordinal))
        {
            urlDomain = _domain;
        }
        else if (url.StartsWith(_presignDomain + "/", StringComparison.Ordinal))
        {
            urlDomain = _presignDomain;
        }
        return urlDomain is null
            ? url
            : FilePaths.DecodeUrlPath(FilePaths.RemoveUrlPathQueryAndFragment(url[(urlDomain.Length + 1)..]));
    }

    private string Presign(HttpVerb verb, string key, TimeSpan expiration, bool scriptable)
    {
        // SDK 用「Expires - 它自己的校正时钟」按秒换算 X-Amz-Expires，时钟被服务端 Date 校正过或取时间跨秒时会差几秒；
        // Java 是精确的固定时长（E2E 断言 86400），所以读回签名里的值，按差额调整 Expires 后重签直到精确
        var expected = (long)expiration.TotalSeconds;
        var skew = 0L;
        for (var attempt = 0; attempt < 10; attempt++)
        {
            var request = new GetPreSignedUrlRequest
            {
                BucketName = _bucket,
                Key = key,
                Verb = verb,
                Expires = DateTime.UtcNow.Add(expiration).AddSeconds(-skew),
                Protocol = _presignProtocol,
            };
            if (scriptable)
            {
                request.ResponseHeaderOverrides.ContentDisposition = "attachment";
            }
            var url = _presigner.GetPreSignedURL(request);
            var actual = ReadExpires(url);
            if (actual == expected)
            {
                return url;
            }
            skew += actual - expected;
        }
        throw new InvalidOperationException("预签名 URL 的有效期无法精确到 " + expected + " 秒");
    }

    private static long ReadExpires(string url)
    {
        const string Name = "X-Amz-Expires=";
        var start = url.IndexOf(Name, StringComparison.Ordinal) + Name.Length;
        var end = start;
        while (end < url.Length && char.IsAsciiDigit(url[end]))
        {
            end++;
        }
        return long.Parse(url.AsSpan(start, end - start), CultureInfo.InvariantCulture);
    }
}
