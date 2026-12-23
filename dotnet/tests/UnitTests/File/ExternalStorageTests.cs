using System.Diagnostics;
using System.Text.Json;
using System.Web;
using FluentFTP.Exceptions;
using Xunit;
using Yudao.Module.Infra.Enums;
using Yudao.Module.Infra.File;
using Yudao.Module.Infra.File.Client;

namespace Yudao.UnitTests.Files;

/// <summary>
/// 外置存储（S3、FTP、SFTP）的纯逻辑：地址与区域推导（S3FileClient#doInit）、预签名与对象名还原（S3FileClient#presignGetUrl）、
/// 远程路径与目录切分（FtpFileClient、SftpFileClient）、配置映射与错误归类。不访问外部服务；真实读写由 HTTP E2E 的
/// <c>--file-storage</c> 用例验收。期望值逐条取自 yudao 9be291b8 的 Java 源码。
/// </summary>
public class ExternalStorageTests
{
    private static FileClientConfig Config(int storage, params (string Name, object? Value)[] fields)
    {
        var map = new Dictionary<string, object?>();
        foreach (var (name, value) in fields)
        {
            map[name] = value;
        }
        using var document = JsonDocument.Parse(JsonSerializer.Serialize(map));
        return FileClientConfigs.ParseRequest(storage, document.RootElement);
    }

    private static S3FileClient S3(string endpoint, string bucket, bool pathStyle, bool? isPublic, string? domain = null, string? region = null)
    {
        var fields = new List<(string, object?)>
        {
            ("endpoint", endpoint), ("bucket", bucket), ("accessKey", "AKIDEXAMPLE"), ("accessSecret", "secret-example-key"),
            ("enablePathStyleAccess", pathStyle), ("enablePublicAccess", isPublic ?? true),
        };
        if (domain is not null)
        {
            fields.Add(("domain", domain));
        }
        if (region is not null)
        {
            fields.Add(("region", region));
        }
        return new S3FileClient(7, Config(FileStorage.S3, [.. fields]));
    }

    private static Dictionary<string, string> Query(string url)
    {
        var parsed = HttpUtility.ParseQueryString(new Uri(url).Query);
        return parsed.AllKeys.ToDictionary(key => key!, key => parsed[key]!);
    }

    // ---------------------------------------------------------------- 地址与区域推导

    [Theory]
    [InlineData("http://127.0.0.1:9000", "bucket", "http://127.0.0.1:9000/bucket")]
    [InlineData("HTTPS://s3.example.com", "b", "HTTPS://s3.example.com/b")]
    [InlineData("oss-cn-beijing.aliyuncs.com", "bucket", "https://bucket.oss-cn-beijing.aliyuncs.com")]
    [InlineData("cos.ap-shanghai.myqcloud.com", "b-1250000000", "https://b-1250000000.cos.ap-shanghai.myqcloud.com")]
    public void BuildDomainFollowsJava(string endpoint, string bucket, string expected) =>
        Assert.Equal(expected, S3Plan.BuildDomain(endpoint, bucket));

    [Theory]
    [InlineData("http://127.0.0.1:9000", "http://127.0.0.1:9000")]
    [InlineData("https://s3.example.com", "https://s3.example.com")]
    [InlineData("s3.cn-north-1.example.com", "https://s3.cn-north-1.example.com")]
    public void BuildEndpointAddsScheme(string endpoint, string expected) => Assert.Equal(expected, S3Plan.BuildEndpoint(endpoint));

    [Theory]
    // 路径风格：去掉结尾的 /bucket
    [InlineData("http://127.0.0.1:9000", "http://127.0.0.1:9000/bucket", "bucket", true, "http://127.0.0.1:9000")]
    // 虚拟主机风格：把 ://bucket. 换成 ://
    [InlineData("http://localhost:9000", "http://bucket.localhost:9000", "bucket", false, "http://localhost:9000")]
    // 自定义域名在路径风格下不以 /bucket 结尾：原样
    [InlineData("http://127.0.0.1:9000", "http://cdn.example.com", "bucket", true, "http://cdn.example.com")]
    // 阿里云、七牛云：用服务商的 endpoint，不用自定义域名
    [InlineData("oss-cn-beijing.aliyuncs.com", "https://static.example.com", "bucket", false, "https://oss-cn-beijing.aliyuncs.com")]
    [InlineData("https://s3-cn-east-1.qiniucs.com", "https://cdn.example.com", "bucket", true, "https://s3-cn-east-1.qiniucs.com")]
    public void BuildPresignerEndpointFollowsJava(string endpoint, string domain, string bucket, bool pathStyle, string expected) =>
        Assert.Equal(expected, S3Plan.BuildPresignerEndpoint(endpoint, domain, bucket, pathStyle));

    [Theory]
    [InlineData("eu-west-1", "http://127.0.0.1:9000", "eu-west-1")] // 配置的区域优先
    [InlineData(null, null, "us-east-1")]
    [InlineData("", "", "us-east-1")]
    [InlineData(null, "http://127.0.0.1:9000", "us-east-1")] // MinIO、RustFS
    [InlineData(null, "https://s3.us-west-2.amazonaws.com", "us-west-2")]
    [InlineData(null, "s3.eu-central-1.amazonaws.com", "eu-central-1")]
    [InlineData(null, "s3-accelerate.amazonaws.com", "us-east-1")]
    [InlineData(null, "s3.accelerate.amazonaws.com", "us-east-1")]
    [InlineData(null, "oss-cn-beijing.aliyuncs.com", "cn-beijing")]
    [InlineData(null, "https://oss-cn-hangzhou.aliyuncs.com", "cn-hangzhou")]
    [InlineData(null, "oss-.aliyuncs.com", "us-east-1")] // 起点等于终点：空串取默认值
    [InlineData(null, "cos.ap-shanghai.myqcloud.com", "ap-shanghai")]
    [InlineData(null, "s3.cn-east-1.qiniucs.com", "us-east-1")] // 七牛云
    [InlineData(null, "S3.US-WEST-2.amazonaws.com", "us-east-1")] // Java 的 URI#getHost 不改大小写，startsWith("s3.") 不成立
    [InlineData(null, "http://my_host:9000", "us-east-1")] // 主机名不合规：getHost 为 null
    [InlineData(null, "http://user:pw@s3.ap-southeast-1.amazonaws.com:443/x", "ap-southeast-1")]
    public void ResolveRegionFollowsJava(string? region, string? endpoint, string expected) =>
        Assert.Equal(expected, S3Plan.ResolveRegion(region, endpoint));

    [Theory]
    [InlineData("s3.amazonaws.com")] // substring(3, 2)：StringIndexOutOfBoundsException
    [InlineData("https://s3.amazonaws.com")]
    [InlineData("cos.myqcloud.com")] // substring(4, 3)
    public void ResolveRegionThrowsWhereJavaThrows(string endpoint) =>
        Assert.Throws<InvalidOperationException>(() => S3Plan.ResolveRegion(null, endpoint));

    [Fact]
    public void PlanCompletesDomainAndDerivesPresignerEndpoint()
    {
        var plan = S3Plan.Plan("http://127.0.0.1:9000", null, "bucket", null, pathStyle: true);
        Assert.Equal(new S3Addresses("http://127.0.0.1:9000/bucket", "http://127.0.0.1:9000", "http://127.0.0.1:9000", "us-east-1"), plan);
        // 配置了 domain 时不补全，presigner 的 endpoint 从 domain 推出
        var custom = S3Plan.Plan("http://127.0.0.1:9000", "http://files.example.com/bucket", "bucket", "ap-1", pathStyle: true);
        Assert.Equal(new S3Addresses("http://files.example.com/bucket", "http://127.0.0.1:9000", "http://files.example.com", "ap-1"), custom);
    }

    // ---------------------------------------------------------------- S3 地址：公开与私有

    [Fact]
    public void PublicAccessReturnsEncodedDirectLink()
    {
        var client = S3("http://127.0.0.1:9000", "pub", pathStyle: true, isPublic: true);
        Assert.Equal("http://127.0.0.1:9000/pub/e2e/a.png", client.PresignGetUrl("e2e/a.png", null));
        // 按路径段编码，+ 原样
        Assert.Equal("http://127.0.0.1:9000/pub/d/%E4%B8%AD%E6%96%87%20a+b.png", client.PresignGetUrl("d/中文 a+b.png", null));
    }

    [Fact]
    public void PublicAccessNullIsPublic()
    {
        var config = Config(FileStorage.S3, ("endpoint", "http://127.0.0.1:9000"), ("bucket", "b"), ("accessKey", "k"), ("accessSecret", "s"),
            ("enablePathStyleAccess", true), ("enablePublicAccess", true));
        // 直接构造一个 enablePublicAccess 缺省的配置：存量数据没有这个键
        using var document = JsonDocument.Parse("""
            {"endpoint":"http://127.0.0.1:9000","bucket":"b","accessKey":"k","accessSecret":"s","enablePathStyleAccess":true}
            """);
        var stored = FileClientConfigs.Convert(config.Class, FileClientConfigs.ToMap(document.RootElement));
        Assert.Null(stored["enablePublicAccess"]);
        Assert.Equal("http://127.0.0.1:9000/b/x.png", new S3FileClient(1, stored).PresignGetUrl("x.png", null));
    }

    [Fact]
    public void PrivateAccessReturnsSigned24HourUrl()
    {
        var client = S3("http://127.0.0.1:1", "e2e", pathStyle: true, isPublic: false);
        var url = client.PresignGetUrl("e2e/dir/a.png", null);
        Assert.StartsWith("http://127.0.0.1:1/e2e/e2e/dir/a.png?X-Amz-", url, StringComparison.Ordinal);
        var query = Query(url);
        Assert.Equal("86400", query["X-Amz-Expires"]);
        Assert.Equal("AWS4-HMAC-SHA256", query["X-Amz-Algorithm"]);
        Assert.StartsWith("AKIDEXAMPLE/", query["X-Amz-Credential"], StringComparison.Ordinal);
        Assert.EndsWith("/us-east-1/s3/aws4_request", query["X-Amz-Credential"], StringComparison.Ordinal);
        Assert.Matches("^[0-9a-f]{64}$", query["X-Amz-Signature"]);
        Assert.False(query.ContainsKey("response-content-disposition"));
    }

    [Fact]
    public void PrivateAccessHonorsExpirationAndRegion()
    {
        var client = S3("http://127.0.0.1:9000", "b", pathStyle: true, isPublic: false, region: "ap-southeast-1");
        var query = Query(client.PresignGetUrl("a.png", 600));
        Assert.Equal("600", query["X-Amz-Expires"]);
        Assert.EndsWith("/ap-southeast-1/s3/aws4_request", query["X-Amz-Credential"], StringComparison.Ordinal);
    }

    [Theory]
    [InlineData("x.svg", true)]
    [InlineData("a/b.html", true)]
    [InlineData("a/b.xml", true)]
    [InlineData("a/b.png", false)]
    [InlineData("a/b.txt", false)]
    [InlineData("a/b.docx", false)]
    public void PrivateScriptableNamesAskForAttachment(string path, bool attachment)
    {
        var client = S3("http://127.0.0.1:9000", "b", pathStyle: true, isPublic: false);
        var query = Query(client.PresignGetUrl(path, null));
        Assert.Equal(attachment, query.TryGetValue("response-content-disposition", out var value) && value == "attachment");
    }

    [Fact]
    public void PublicScriptableNamesAreNotSigned()
    {
        // 公开访问不签名，不带 response-content-disposition（上传时已在对象上写了 Content-Disposition）
        var client = S3("http://127.0.0.1:9000", "b", pathStyle: true, isPublic: true);
        Assert.Equal("http://127.0.0.1:9000/b/x.svg", client.PresignGetUrl("x.svg", null));
    }

    [Fact]
    public void PresignPutIsSigned24HourWithoutChecksumParameters()
    {
        foreach (var isPublic in new[] { true, false })
        {
            var client = S3("http://127.0.0.1:1", "e2e", pathStyle: true, isPublic);
            var url = client.PresignPutUrl("e2e/x/20261220/direct.png");
            Assert.StartsWith("http://127.0.0.1:1/e2e/e2e/x/20261220/direct.png?X-Amz-", url, StringComparison.Ordinal);
            var query = Query(url);
            Assert.Equal("86400", query["X-Amz-Expires"]);
            Assert.Equal("host", query["X-Amz-SignedHeaders"]);
            // 校验和参数会让没有带对应头的直传 PUT 签名不符
            Assert.DoesNotContain(query.Keys, key => key.Contains("checksum", StringComparison.OrdinalIgnoreCase));
        }
    }

    [Fact]
    public void PresignEncodesSpecialKeysByCanonicalRules()
    {
        var client = S3("http://127.0.0.1:1", "e2e", pathStyle: true, isPublic: false);
        var url = client.PresignGetUrl("d/中文 a+b.png", null);
        // SigV4 规范编码：+ 写成 %2B，空格 %20
        Assert.StartsWith("http://127.0.0.1:1/e2e/d/%E4%B8%AD%E6%96%87%20a%2Bb.png?X-Amz-", url, StringComparison.Ordinal);
        Assert.Equal("d/中文 a+b.png", Uri.UnescapeDataString(new Uri(url).AbsolutePath["/e2e/".Length..]));
    }

    [Fact]
    public void VirtualHostStyleUsesBucketHostAndEndpointWithoutBucket()
    {
        var client = S3("http://localhost:9000", "bkt", pathStyle: false, isPublic: false, domain: "http://bkt.localhost:9000");
        var url = client.PresignGetUrl("v.png", null);
        Assert.StartsWith("http://bkt.localhost:9000/v.png?X-Amz-", url, StringComparison.Ordinal);
        Assert.StartsWith("http://bkt.localhost:9000/dir/v.png?X-Amz-", client.PresignPutUrl("dir/v.png"), StringComparison.Ordinal);
    }

    [Fact]
    public void HttpsEndpointProducesHttpsUrls()
    {
        var client = S3("https://s3.example.com", "bkt", pathStyle: true, isPublic: false);
        Assert.StartsWith("https://s3.example.com/bkt/a.png?X-Amz-", client.PresignGetUrl("a.png", null), StringComparison.Ordinal);
        Assert.StartsWith("https://s3.example.com/bkt/a.png?X-Amz-", client.PresignPutUrl("a.png"), StringComparison.Ordinal);
    }

    // ---------------------------------------------------------------- S3 presignGetUrl 第 1 步：URL 还原对象名

    [Fact]
    public void ObjectNameRestoresFromDomainAndPresignDomainUrls()
    {
        var client = S3("http://127.0.0.1:9000", "bkt", pathStyle: true, isPublic: false);
        // 以 domain 开头：去掉域名、查询串、片段，按 URL 路径解码（+ 保持字面）
        Assert.Equal("d/中文 a+b.png", client.ObjectName("http://127.0.0.1:9000/bkt/d/%E4%B8%AD%E6%96%87%20a+b.png"));
        Assert.Equal("d/a.png", client.ObjectName("http://127.0.0.1:9000/bkt/d/a.png?X-Amz-Signature=abc#frag"));
        // 已签发的预签名地址（presignDomain 与 domain 相同）：还原出原对象名，重新签名不会把整个 URL 当对象名
        var signed = client.PresignGetUrl("d/中文 a+b.png", null);
        Assert.Equal("d/中文 a+b.png", client.ObjectName(signed));
        // 裸路径约定已经是未编码的对象名：不解码
        Assert.Equal("d/a%20b.png", client.ObjectName("d/a%20b.png"));
        Assert.Equal("other/http://x", client.ObjectName("other/http://x"));
    }

    [Fact]
    public void ObjectNameRecognizesProviderDomainWhenCustomDomainIsConfigured()
    {
        // 阿里云 OSS 配置自定义域名：presigner 只能用服务商的 endpoint，签出的地址与 domain 不同，要靠 presignDomain 识别
        var client = S3("oss-cn-beijing.aliyuncs.com", "bkt", pathStyle: false, isPublic: false, domain: "https://static.example.com");
        var signed = client.PresignGetUrl("a/b c.png", null);
        Assert.StartsWith("https://bkt.oss-cn-beijing.aliyuncs.com/a/b%20c.png?X-Amz-", signed, StringComparison.Ordinal);
        Assert.Equal("a/b c.png", client.ObjectName(signed));
        Assert.Equal("a/b c.png", client.ObjectName("https://static.example.com/a/b%20c.png"));
        var resigned = client.PresignGetUrl(signed, 60);
        Assert.StartsWith("https://bkt.oss-cn-beijing.aliyuncs.com/a/b%20c.png?X-Amz-", resigned, StringComparison.Ordinal);
        Assert.Equal("60", Query(resigned)["X-Amz-Expires"]);
    }

    [Fact]
    public void PublicAccessOfDatabaseUrlRebuildsDirectLink()
    {
        var client = S3("http://127.0.0.1:9000", "bkt", pathStyle: true, isPublic: true);
        Assert.Equal("http://127.0.0.1:9000/bkt/d/a.png", client.PresignGetUrl("http://127.0.0.1:9000/bkt/d/a.png?X-Amz-Signature=abc", null));
    }

    [Fact]
    public void DomainWithTrailingSlashKeepsJavaConcatenation()
    {
        // Java 照 domain + "/" 拼接，不去掉 domain 结尾的 /
        var client = S3("http://127.0.0.1:9000", "bkt", pathStyle: true, isPublic: true, domain: "http://cdn.example.com/");
        Assert.Equal("http://cdn.example.com//a.png", client.PresignGetUrl("a.png", null));
    }

    // ---------------------------------------------------------------- 客户端构造与配置映射

    [Theory]
    [InlineData("s3.amazonaws.com")] // 区域推导失败
    [InlineData("http://")] // 没有主机
    [InlineData("https://a b/c")] // 含空格，Java 的 URI.create 抛 IllegalArgumentException
    public void InvalidS3EndpointFailsToConstruct(string endpoint) =>
        Assert.Throws<InvalidOperationException>(() => S3(endpoint, "b", pathStyle: true, isPublic: true));

    [Fact]
    public void S3EndpointErrorDoesNotLeakCredentialsOrEndpoint()
    {
        var exception = Assert.Throws<InvalidOperationException>(() => S3("http://user:topsecret@bad host", "b", pathStyle: true, isPublic: true));
        Assert.DoesNotContain("topsecret", exception.Message, StringComparison.Ordinal);
        Assert.DoesNotContain("secret-example-key", exception.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void FactoryBuildsEachExternalStorage()
    {
        var factory = new FileClientFactory(null!, null!);
        var ftp = Config(FileStorage.Ftp, ("basePath", "/upload"), ("domain", "http://api.example.com"), ("host", "127.0.0.1"), ("port", 21),
            ("username", "u"), ("password", "p"), ("mode", "Passive"));
        var sftp = Config(FileStorage.Sftp, ("basePath", "/upload"), ("domain", "http://api.example.com"), ("host", "127.0.0.1"), ("port", 22),
            ("username", "u"), ("password", "p"));
        var s3 = Config(FileStorage.S3, ("endpoint", "http://127.0.0.1:9000"), ("bucket", "b"), ("accessKey", "k"), ("accessSecret", "s"),
            ("enablePathStyleAccess", true), ("enablePublicAccess", true));
        Assert.IsType<FtpFileClient>(factory.Create(11, ftp));
        Assert.IsType<SftpFileClient>(factory.Create(12, sftp));
        var created = Assert.IsType<S3FileClient>(factory.Create(20, s3));
        Assert.Equal(20, created.Id);
    }

    /// <summary>
    /// FileClientFactoryImpl：客户端按配置编号保留，内容不变时复用；storage 变了仍用原存储器；换成其它类型的配置后，只有 DB 还能取到客户端。
    /// </summary>
    [Fact]
    public void FactoryKeepsUsedClients()
    {
        var factory = new FileClientFactory(null!, null!);
        var local = Config(FileStorage.Local, ("basePath", "/upload"), ("domain", "http://api.example.com"));
        var moved = Config(FileStorage.Local, ("basePath", "/moved"), ("domain", "http://api.example.com"));
        var db = Config(FileStorage.Db, ("domain", "http://api.example.com"));

        // 没用过；第一次创建时类型不一致，不留下客户端
        Assert.Throws<InvalidOperationException>(() => factory.GetUsed(1));
        Assert.Throws<InvalidOperationException>(() => factory.CreateOrUpdate(1, FileStorage.Db, local));
        Assert.Throws<InvalidOperationException>(() => factory.GetUsed(1));

        var client = Assert.IsType<LocalFileClient>(factory.CreateOrUpdate(1, FileStorage.Local, local));
        Assert.Same(client, factory.CreateOrUpdate(1, FileStorage.Db, local));
        Assert.Same(client, factory.GetUsed(1));
        var changed = Assert.IsType<LocalFileClient>(factory.CreateOrUpdate(1, FileStorage.Db, moved));
        Assert.NotSame(client, changed);
        Assert.Same(changed, factory.GetUsed(1));

        Assert.Throws<InvalidOperationException>(() => factory.CreateOrUpdate(1, FileStorage.Db, db));
        Assert.Throws<InvalidOperationException>(() => factory.GetUsed(1));
        Assert.IsType<LocalFileClient>(factory.CreateOrUpdate(1, FileStorage.Local, local));

        Assert.IsType<DbFileClient>(factory.CreateOrUpdate(2, FileStorage.Db, db));
        Assert.IsType<DbFileClient>(factory.CreateOrUpdate(2, FileStorage.Local, local));
        Assert.IsType<DbFileClient>(factory.GetUsed(2));
    }

    [Theory]
    [InlineData("Bogus")]
    [InlineData("passive")]
    [InlineData("PASSIVE")]
    [InlineData("active")]
    [InlineData(" Active")]
    public void FtpModeIsExactlyActiveOrPassive(string mode)
    {
        var config = Config(FileStorage.Ftp, ("basePath", "/upload"), ("domain", "http://api.example.com"), ("host", "127.0.0.1"), ("port", 21),
            ("username", "u"), ("password", "p"), ("mode", mode));
        var exception = Assert.Throws<InvalidOperationException>(() => new FtpFileClient(1, config));
        Assert.Contains("FtpMode." + mode, exception.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void FtpModeAcceptsBothNames()
    {
        Assert.True(FtpFileClient.ParseMode("Active"));
        Assert.False(FtpFileClient.ParseMode("Passive"));
    }

    // ---------------------------------------------------------------- 代理：只看环境变量

    [Fact]
    public void ProxyWithoutEnvironmentBypassesEverything()
    {
        var proxy = new EnvironmentProxy(null, null, null);
        Assert.True(proxy.IsBypassed(new Uri("http://s3.example.com")));
        Assert.Null(proxy.GetProxy(new Uri("https://s3.example.com")));
    }

    [Fact]
    public void ProxyPicksByTargetScheme()
    {
        var proxy = new EnvironmentProxy("http://proxy.local:3128", "secure-proxy.local:3129", null);
        Assert.Equal(new Uri("http://proxy.local:3128"), proxy.GetProxy(new Uri("http://s3.example.com")));
        Assert.Equal(new Uri("http://secure-proxy.local:3129"), proxy.GetProxy(new Uri("https://s3.example.com")));
        // 只配了 HTTP_PROXY 时，https 目标不走代理
        Assert.Null(new EnvironmentProxy("http://proxy.local:3128", null, null).GetProxy(new Uri("https://s3.example.com")));
    }

    [Theory]
    [InlineData("http://localhost:9000", true)]
    [InlineData("http://127.0.0.1:9000", true)]
    [InlineData("http://[::1]:9000", true)]
    [InlineData("http://bucket.localhost:9000", false)] // 只有 localhost 本身与回环地址总是绕过
    [InlineData("http://s3.other.org", false)]
    [InlineData("http://example.com", true)] // NO_PROXY 的主机名条目
    [InlineData("http://a.example.com", true)] // 及其子域
    [InlineData("http://badexample.com", false)] // 不是子域
    [InlineData("http://x.internal", true)] // 前导点的条目
    [InlineData("http://10.1.2.3", true)] // CIDR
    [InlineData("http://11.1.2.3", false)]
    [InlineData("http://192.168.0.7", true)] // 单个 IP
    [InlineData("http://only8080.test:8080", true)] // 带端口的条目：端口相同
    [InlineData("http://only8080.test:9090", false)]
    public void ProxyNoProxyRulesFollowGo(string target, bool bypassed)
    {
        var proxy = new EnvironmentProxy("http://proxy.local:3128", null, "example.com, .internal,10.0.0.0/8,192.168.0.7,only8080.test:8080");
        Assert.Equal(bypassed, proxy.IsBypassed(new Uri(target)));
        Assert.Equal(bypassed, proxy.GetProxy(new Uri(target)) is null);
    }

    [Fact]
    public void ProxyStarBypassesAllAndUserInfoBecomesCredentials()
    {
        Assert.True(new EnvironmentProxy("http://proxy.local:3128", null, "*").IsBypassed(new Uri("http://s3.example.com")));
        var proxy = new EnvironmentProxy("http://user%40corp:p%3Ass@proxy.local:3128", null, null);
        var credential = proxy.Credentials!.GetCredential(new Uri("http://proxy.local:3128"), "Basic")!;
        Assert.Equal(("user@corp", "p:ss"), (credential.UserName, credential.Password));
    }

    // ---------------------------------------------------------------- FTP、SFTP 路径

    [Theory]
    // 绝对基础路径
    [InlineData("/upload", "20261220/a.png", "/upload/20261220/a.png", "/upload/20261220/", "a.png")]
    [InlineData("/upload", "a.png", "/upload/a.png", "/upload/", "a.png")]
    // 相对基础路径（按登录目录解析）
    [InlineData("up/files", "d/e/中文 a+b.png", "up/files/d/e/中文 a+b.png", "up/files/d/e/", "中文 a+b.png")]
    // 基础路径带结尾的 /：照 Java 直接拼接，目录里留下空段
    [InlineData("/upload/", "a.png", "/upload//a.png", "/upload//", "a.png")]
    [InlineData(null, "a.png", "null/a.png", "null/", "a.png")]
    public void RemotePathFollowsJavaGetFilePath(string? basePath, string path, string filePath, string dir, string name) =>
        Assert.Equal((filePath, dir, name), RemotePaths.Split(basePath, path));

    [Theory]
    [InlineData("/upload/20261220/", new[] { "", "upload", "20261220" })]
    [InlineData("up/files/d/", new[] { "up", "files", "d" })]
    [InlineData("a//b\\c/", new[] { "a", "b", "c" })]
    [InlineData("/upload//", new[] { "", "upload" })]
    [InlineData("  /a  ", new[] { "", "a" })]
    [InlineData("a", new[] { "a" })]
    [InlineData("", new[] { "" })]
    [InlineData("/", new string[0])]
    [InlineData("///", new string[0])]
    public void SplitDirsMatchesJavaSplit(string dir, string[] expected) => Assert.Equal(expected, RemotePaths.SplitDirs(dir));

    // ---------------------------------------------------------------- 错误归类

    [Fact]
    public void FtpFileUnavailableOnlyForReply550()
    {
        Assert.True(FtpErrors.IsFileUnavailable(new FtpCommandException("550", "No such file or directory")));
        Assert.False(FtpErrors.IsFileUnavailable(new FtpCommandException("553", "Could not create file")));
        Assert.False(FtpErrors.IsFileUnavailable(new FtpCommandException("530", "Login incorrect")));
        Assert.False(FtpErrors.IsFileUnavailable(new IOException("550")));
        Assert.False(FtpErrors.IsFileUnavailable(new TimeoutException()));
    }

    // ---------------------------------------------------------------- 流的所有权

    [Fact]
    public async Task OwnedStreamDisposesInnerThenOwners()
    {
        var order = new List<string>();
        var inner = new TrackingStream(order);
        var owner = new TrackingOwner(order, "owner");
        await using (new OwnedStream(inner, owner))
        {
        }
        Assert.Equal(["inner", "owner"], order);

        order.Clear();
        var sync = new OwnedStream(new TrackingStream(order), new TrackingOwner(order, "owner"));
        sync.Dispose();
        sync.Dispose();
        Assert.Equal(["inner", "owner"], order);
    }

    [Fact]
    public async Task OwnedStreamIsReadOnlyForwarding()
    {
        await using var stream = new OwnedStream(new MemoryStream([1, 2, 3, 4]));
        Assert.True(stream.CanRead);
        Assert.False(stream.CanSeek);
        Assert.False(stream.CanWrite);
        var buffer = new byte[3];
        Assert.Equal(3, await stream.ReadAsync(buffer, TestContext.Current.CancellationToken));
        Assert.Equal(new byte[] { 1, 2, 3 }, buffer);
        Assert.Throws<NotSupportedException>(() => stream.Length);
        Assert.Throws<NotSupportedException>(() => stream.Write([1], 0, 1));
    }

    // ---------------------------------------------------------------- 连不上服务：快速失败，按系统异常

    [Fact]
    public async Task UnreachableS3FailsFastOnEveryOperation()
    {
        // 127.0.0.1:1 没有服务监听（E2E 用同一个地址）：上传、读取、删除都抛异常，不挂起；预签名只在本地计算，照常返回
        var client = S3("http://127.0.0.1:1", "e2e", pathStyle: true, isPublic: false);
        using var cancellation = new CancellationTokenSource(TimeSpan.FromSeconds(60));
        var watch = Stopwatch.StartNew();
        using (var content = new MemoryStream([1, 2, 3]))
        {
            await Assert.ThrowsAnyAsync<Exception>(() => client.UploadAsync(content, "a.png", "image/png", null, cancellation.Token));
        }
        await Assert.ThrowsAnyAsync<Exception>(() => client.OpenAsync("a.png", cancellation.Token));
        await Assert.ThrowsAnyAsync<Exception>(() => client.DeleteAsync("a.png", cancellation.Token));
        Assert.True(watch.Elapsed < TimeSpan.FromSeconds(45), $"连接被拒绝的 endpoint 应快速失败，实际 {watch.Elapsed}");
        Assert.StartsWith("http://127.0.0.1:1/e2e/a.png?X-Amz-", client.PresignPutUrl("a.png"), StringComparison.Ordinal);
    }

    [Fact]
    public async Task UnreachableFtpAndSftpFail()
    {
        var factory = new FileClientFactory(null!, null!);
        var ftp = factory.Create(1, Config(FileStorage.Ftp, ("basePath", "/upload"), ("domain", "http://api.example.com"), ("host", "127.0.0.1"),
            ("port", 1), ("username", "u"), ("password", "p"), ("mode", "Passive")));
        var sftp = factory.Create(2, Config(FileStorage.Sftp, ("basePath", "/upload"), ("domain", "http://api.example.com"), ("host", "127.0.0.1"),
            ("port", 1), ("username", "u"), ("password", "p")));
        using var cancellation = new CancellationTokenSource(TimeSpan.FromSeconds(60));
        foreach (var client in new[] { ftp, sftp })
        {
            using var content = new MemoryStream([1, 2, 3]);
            await Assert.ThrowsAnyAsync<Exception>(() => client.UploadAsync(content, "a.png", "image/png", null, cancellation.Token));
            await Assert.ThrowsAnyAsync<Exception>(() => client.OpenAsync("a.png", cancellation.Token));
            await Assert.ThrowsAnyAsync<Exception>(() => client.DeleteAsync("a.png", cancellation.Token));
        }
    }

    [Fact]
    public void NonS3StoragesDoNotSupportPresign()
    {
        var factory = new FileClientFactory(null!, null!);
        IFileClient ftp = factory.Create(1, Config(FileStorage.Ftp, ("basePath", "/upload"), ("domain", "http://api.example.com"),
            ("host", "127.0.0.1"), ("port", 21), ("username", "u"), ("password", "p"), ("mode", "Passive")));
        IFileClient sftp = factory.Create(2, Config(FileStorage.Sftp, ("basePath", "/upload"), ("domain", "http://api.example.com"),
            ("host", "127.0.0.1"), ("port", 22), ("username", "u"), ("password", "p")));
        foreach (var client in new[] { ftp, sftp })
        {
            Assert.Equal("不支持的操作", Assert.Throws<NotSupportedException>(() => client.PresignPutUrl("a.png")).Message);
            Assert.Equal("不支持的操作", Assert.Throws<NotSupportedException>(() => client.PresignGetUrl("a.png", null)).Message);
        }
    }

    private sealed class TrackingStream(List<string> order) : MemoryStream
    {
        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                order.Add("inner");
            }
            base.Dispose(disposing);
        }
    }

    private sealed class TrackingOwner(List<string> order, string name) : IDisposable
    {
        public void Dispose() => order.Add(name);
    }
}
