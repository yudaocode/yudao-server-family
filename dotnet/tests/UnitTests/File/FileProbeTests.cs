using System.Text.Json;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Module.Infra.Enums;
using Yudao.Module.Infra.File;
using Yudao.Module.Infra.File.Client;

namespace Yudao.UnitTests.Files;

/// <summary>
/// 文件模块工具函数与配置转换的 Java 对照：期望来自 Go 同名用例表（<c>output/go/file-probe/FileProbe.java</c> 在 JDK 17.0.17、hutool 5.8.48、
/// Spring 6.2.19、Jackson 2.21.4 上的实跑，每行 [kind, input, Java 结果]），被测逻辑逐字取自 yudao 9be291b8。
/// </summary>
public class FileProbeTests
{
    /// <summary>用例表的行数：读取中断或文件被截短时测试失败，而不是少比对几条。</summary>
    private const int JavaProbeCases = 452;

    [Fact]
    public void MatchesJavaProbe()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "File", "testdata", "java_probe.jsonl");
        var failures = new List<string>();
        var cases = 0;
        foreach (var line in System.IO.File.ReadLines(path))
        {
            var item = JsonSerializer.Deserialize<string[]>(line)!;
            var (kind, input, want) = (item[0], item[1], item[2]);
            var got = Probe(kind, input);
            if (got != want)
            {
                failures.Add($"{kind}({input}) = {got}，Java {want}");
            }
            cases++;
        }
        Assert.Empty(failures);
        Assert.Equal(JavaProbeCases, cases);
    }

    /// <summary>
    /// 主机或端口不合法的登记地址按系统异常，文案固定、不带原地址的查询串与用户信息（公共 E2E
    /// test_infra_apilog.test_unparsable_file_url_error_hides_url，同 Go TestParseErrorsHideInput）。
    /// </summary>
    [Theory]
    [InlineData("https://[::1/a.png?sig=secret-sig")]
    [InlineData("https://[zz::1]/a.png?sig=secret-sig")]
    [InlineData("https://[::1]x/a.png?sig=secret-sig")]
    [InlineData("https://example.invalid:bad-port/a.png?sig=secret-sig")]
    [InlineData("https://user:pass@example.invalid:8x/a.png?sig=secret-sig")]
    public void UnparsableHostHidesInput(string raw)
    {
        var exception = Assert.Throws<FormatException>(() => FilePaths.RemoveUrlQuery(raw));
        Assert.Equal("文件 URL 无法解析", exception.Message);
    }

    [Fact]
    public void BracketedIpv6WithoutPortIsKept() => Assert.Equal("http://[::1]/x", FilePaths.RemoveUrlQuery("http://[::1]/x?y=1"));

    private static string Valid(Action action)
    {
        try
        {
            action();
            return "OK";
        }
        catch (ServiceException exception) when (exception.Code == ErrorCodeConstants.FilePathInvalid.Code)
        {
            return "INVALID";
        }
    }

    private static string Probe(string kind, string input)
    {
        switch (kind)
        {
            case "extName":
                return FilePaths.ExtName(input);
            case "getName":
                return FilePaths.GetName(input);
            case "validFileName":
                return Valid(() => FilePaths.ValidateFileName(input));
            case "validPath":
                return Valid(() => FilePaths.ValidatePath(input));
            case "validDir":
                return FilePaths.IsDirectoryValid(input) ? "OK" : "INVALID";
            case "encodeSegment":
                return FilePaths.EncodeUrlPathSegment(input);
            case "encodePath":
                return FilePaths.EncodeUrlPath(input);
            case "decodePath":
                try
                {
                    return FilePaths.DecodeUrlPath(input);
                }
                catch (ArgumentException)
                {
                    return "ERR IllegalArgumentException";
                }
            case "removeQuery":
                string got;
                try
                {
                    got = FilePaths.RemoveUrlQuery(input);
                }
                catch (FormatException exception)
                {
                    return "ERR " + exception.Message;
                }
                // 相对地址拼进程的工作目录（hutool 回退到 new File(url).toURI()）：期望值里探针的工作目录换成了 {workdir}
                var prefix = "file:" + FilePaths.RebuildPath(Directory.GetCurrentDirectory().Replace('\\', '/').TrimEnd('/')) + "/";
                return got.StartsWith(prefix, StringComparison.Ordinal) ? "file:{workdir}/" + got[prefix.Length..] : got;
            case "fallback":
                return FilePaths.FallbackFilename(input);
            case "subAfterGet":
                var index = input.IndexOf("/get/", StringComparison.Ordinal);
                return index < 0 ? "" : input[(index + "/get/".Length)..];
            case "parseDb":
                try
                {
                    return FileClientConfigs.ParseStored(input).ToJson();
                }
                catch (FileConfigFormatException exception)
                {
                    return "ERR " + exception.JavaName;
                }
        }
        if (kind.StartsWith("toBean:", StringComparison.Ordinal))
        {
            var storage = int.Parse(kind["toBean:".Length..], System.Globalization.CultureInfo.InvariantCulture);
            using var document = JsonDocument.Parse(input);
            try
            {
                return FileClientConfigs.Convert(FileClientConfigs.ClassOf(storage)!, FileClientConfigs.ToMap(document.RootElement)).ToJson();
            }
            catch (FileConfigFormatException exception)
            {
                return "ERR " + exception.JavaName;
            }
        }
        throw new InvalidOperationException("未知的用例类型 " + kind);
    }

    [Theory]
    [InlineData("a.png", "inline;filename=\"a.png\";filename*=UTF-8''a.png")]
    [InlineData("中文 a.png", "inline;filename=\"__ a.png\";filename*=UTF-8''%E4%B8%AD%E6%96%87%20a.png")]
    [InlineData("a\"b\\c.png", "inline;filename=\"a\\\"b\\\\c.png\";filename*=UTF-8''a%22b%5Cc.png")]
    [InlineData("\U0001F600.png", "inline;filename=\"__.png\";filename*=UTF-8''%F0%9F%98%80.png")]
    [InlineData("", "inline;filename=\"download\";filename*=UTF-8''")]
    public void ContentDispositionMatchesJava(string filename, string expected) =>
        Assert.Equal(expected, FilePaths.ContentDisposition("inline", filename));

    /// <summary>落单的代理项按 Java String#getBytes(UTF_8) 写成 ?，编码为 %3F。</summary>
    [Fact]
    public void LoneSurrogateEncodesAsQuestionMark() =>
        Assert.Equal("a%3Fb", FilePaths.EncodeUrlPathSegment("a\uD800b"));

    [Theory]
    [InlineData("1.0E-7", "1.0E-7")]
    [InlineData("1.0E21", "1.0E+21")]
    [InlineData("123.45", "123.45")]
    [InlineData("1.0E-5", "0.000010")]
    [InlineData("-2.5", "-2.5")]
    public void BigDecimalStringMatchesJava(string doubleText, string expected) =>
        Assert.Equal(expected, FileClientConfigs.BigDecimalString(doubleText));

    /// <summary>响应体的配置：<c>@class</c> 在前，其余字段按声明顺序，null 照常输出。</summary>
    [Fact]
    public void ResponseJsonKeepsClassFirstAndNulls()
    {
        var config = FileClientConfigs.ParseStored(
            "{\"accessKey\":\"k\",\"@class\":\"cn.iocoder.yudao.module.infra.framework.file.core.client.s3.S3FileClientConfig\"}");
        var json = JsonSerializer.Serialize(config);
        Assert.Equal("{\"@class\":\"cn.iocoder.yudao.module.infra.framework.file.core.client.s3.S3FileClientConfig\",\"endpoint\":null,"
            + "\"domain\":null,\"bucket\":null,\"accessKey\":\"k\",\"accessSecret\":null,\"enablePathStyleAccess\":null,"
            + "\"enablePublicAccess\":null,\"region\":null}", json);
    }

    [Theory]
    [InlineData(1, "{\"domain\":\"\"}", "domain 不能为空")]
    [InlineData(1, "{\"domain\":\"not a url\"}", "domain 必须是 URL 格式")]
    [InlineData(10, "{\"domain\":\"http://a\"}", "基础路径不能为空")]
    [InlineData(11, "{\"basePath\":\"/\",\"domain\":\"http://a\",\"host\":\"h\",\"username\":\"u\",\"password\":\"p\",\"mode\":\"Active\"}",
        "port 不能为空")]
    [InlineData(12, "{\"basePath\":\"/\",\"domain\":\"http://a\",\"host\":\"h\",\"port\":22,\"username\":\"u\",\"password\":\"p\"}", null)]
    [InlineData(20, "{\"endpoint\":\"s3.qiniucs.com\",\"bucket\":\"b\",\"accessKey\":\"k\",\"accessSecret\":\"s\","
        + "\"enablePathStyleAccess\":false,\"enablePublicAccess\":true}", "domain 不能为空")]
    public void ViolationFollowsDeclarationOrder(int storage, string json, string? expected)
    {
        using var document = JsonDocument.Parse(json);
        if (expected is null)
        {
            Assert.Equal(storage, FileClientConfigs.ParseRequest(storage, document.RootElement).Storage);
            return;
        }
        var error = Assert.Throws<ServiceException>(() => FileClientConfigs.ParseRequest(storage, document.RootElement));
        Assert.Equal("请求参数不正确:" + expected, error.Message);
    }

    /// <summary>
    /// 期望来自 Go 同名用例（<c>output/go/file-probe/UploadProbe.java</c>，tika-core 3.3.1、hutool 5.8.48、JDK 17.0.17）对
    /// <c>FileType/testdata/corpus.zip</c> 的 377 份语料各配 59 个文件名的实跑（<c>File/testdata/upload_probe.tsv.gz</c>，每行
    /// [语料, 文件名, upload, attach]）：
    /// <list type="bullet">
    /// <item>upload：按头部内容与文件名识别的类型、FileServiceImpl#validateContentType 是否放行、appendExtension 后的文件名；</item>
    /// <item>attach：FileTypeUtils#writeAttachment 选定的 Content-Type、inline/attachment 与是否加 CSP sandbox。</item>
    /// </list>
    /// </summary>
    [Fact]
    public async Task UploadAndAttachmentMatchJava()
    {
        var corpus = new Dictionary<string, byte[]>(StringComparer.Ordinal);
        await using (var archive = await System.IO.Compression.ZipFile.OpenReadAsync(
            Path.Combine(AppContext.BaseDirectory, "FileType", "testdata", "corpus.zip"), TestContext.Current.CancellationToken))
        {
            foreach (var entry in archive.Entries)
            {
                await using var stream = await entry.OpenAsync(TestContext.Current.CancellationToken);
                using var buffer = new MemoryStream();
                await stream.CopyToAsync(buffer, TestContext.Current.CancellationToken);
                corpus[entry.FullName[(entry.FullName.LastIndexOf('/') + 1)..]] = buffer.ToArray();
            }
        }
        var failures = new List<string>();
        var cases = 0;
        await using var file = System.IO.File.OpenRead(Path.Combine(AppContext.BaseDirectory, "File", "testdata", "upload_probe.tsv.gz"));
        await using var gzip = new System.IO.Compression.GZipStream(file, System.IO.Compression.CompressionMode.Decompress);
        using var reader = new StreamReader(gzip, System.Text.Encoding.UTF8);
        while (await reader.ReadLineAsync(TestContext.Current.CancellationToken) is { } line)
        {
            var fields = line.Split('\t');
            Assert.True(fields.Length == 4, "行格式不对: " + line);
            var data = corpus.GetValueOrDefault(fields[0]);
            Assert.True(data is not null, $"语料 {fields[0]} 不在 corpus.zip 里");
            var name = fields[1];
            var upload = UploadResult(data.AsSpan(0, Math.Min(data.Length, Yudao.Module.Infra.File.FileType.FileTypeUtils.DetectLimit)), name);
            if (upload != fields[2])
            {
                failures.Add($"upload {fields[0]} \"{name}\" = {upload}，Java {fields[2]}");
            }
            var attach = await AttachResultAsync(data, name);
            if (attach != fields[3])
            {
                failures.Add($"attach {fields[0]} \"{name}\" = {attach}，Java {fields[3]}");
            }
            cases++;
        }
        Assert.Empty(failures);
        Assert.Equal(377 * 59, cases);
    }

    private static string UploadResult(ReadOnlySpan<byte> head, string name)
    {
        var type = Yudao.Module.Infra.File.FileType.FileTypeUtils.GetMimeType(head, name);
        try
        {
            FileService.ValidateContentType(type, name);
        }
        catch (ServiceException exception) when (exception.Code == ErrorCodeConstants.FileTypeNotAllowed.Code)
        {
            return type + " NOT_ALLOWED";
        }
        return type + " OK " + FileService.AppendExtension(name, type);
    }

    private static async Task<string> AttachResultAsync(byte[] data, string name)
    {
        var context = new DefaultHttpContext();
        using var body = new MemoryStream();
        context.Response.Body = body;
        using var content = new MemoryStream(data);
        await FileAttachments.WriteAsync(context.Response, name, content, NullLogger.Instance, TestContext.Current.CancellationToken);
        Assert.True(data.AsSpan().SequenceEqual(body.ToArray()), $"attach \"{name}\" 输出的内容与原文不同");
        Assert.Equal("nosniff", context.Response.Headers["X-Content-Type-Options"].ToString());
        var disposition = context.Response.Headers.ContentDisposition.ToString();
        var separator = disposition.IndexOf(';', StringComparison.Ordinal);
        // HTTP 响应会由实现补上 charset，Java 探针直接调用 FileTypeUtils，不经过 CharacterEncodingFilter；比较时去掉过滤器追加的后缀。
        var contentType = context.Response.ContentType;
        if (contentType?.EndsWith(";charset=UTF-8", StringComparison.Ordinal) == true)
        {
            contentType = contentType[..^";charset=UTF-8".Length];
        }
        var result = contentType + " " + (separator < 0 ? disposition : disposition[..separator]);
        return context.Response.Headers.ContentSecurityPolicy.ToString() == "sandbox" ? result + " sandbox" : result;
    }

    /// <summary>下载响应头：类型、inline/attachment、CSP sandbox、nosniff；响应体与原文相同，不设 Content-Length。</summary>
    [Fact]
    public async Task AttachmentHeadersAndBody()
    {
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3];
        var context = new DefaultHttpContext();
        using var body = new MemoryStream();
        context.Response.Body = body;
        using var content = new MemoryStream(jpeg);
        await FileAttachments.WriteAsync(context.Response, "照片.jpg", content, NullLogger.Instance, TestContext.Current.CancellationToken);
        Assert.Equal("image/jpeg;charset=UTF-8", context.Response.ContentType);
        Assert.Equal("inline;filename=\"__.jpg\";filename*=UTF-8''%E7%85%A7%E7%89%87.jpg", context.Response.Headers.ContentDisposition.ToString());
        Assert.Equal("nosniff", context.Response.Headers["X-Content-Type-Options"].ToString());
        Assert.False(context.Response.Headers.ContainsKey("Content-Security-Policy"));
        Assert.Null(context.Response.ContentLength);
        Assert.Equal(jpeg, body.ToArray());
    }
}
