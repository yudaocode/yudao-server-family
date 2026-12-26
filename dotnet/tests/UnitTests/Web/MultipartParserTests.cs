using System.Text;
using Microsoft.AspNetCore.Http;
using Xunit;
using Yudao.Framework.Common.Exceptions;
using Yudao.Framework.Web.Binding;
using Yudao.Framework.Web.Multipart;

namespace Yudao.UnitTests.Web;

/// <summary>
/// 按 Servlet/Tomcat 语义解析 multipart（<see cref="ServletMultipart"/>）：用例来自公共 E2E 的 multipart 场景
/// （test_auth_regressions 的 logout 取 multipart 文本字段与参数上限、test_request_limits 的 test_multipart_limits_and_errors、
/// test_infra_file 的 test_filename_follows_spring_content_disposition），在解析器层面验证。
/// </summary>
public class MultipartParserTests
{
    private static readonly string[] ParameterOrder = ["q", "a", "b"];
    private static readonly string[] QueryThenField = ["not-a-token", "real"];
    private static readonly string[] QueryOnly = ["not-a-token"];

    private static DefaultHttpContext Context(byte[] body, string contentType = "multipart/form-data; boundary=x", string method = "POST",
        string query = "", bool declareLength = true)
    {
        var context = new DefaultHttpContext();
        context.Request.Method = method;
        context.Request.QueryString = new QueryString(query);
        context.Request.ContentType = contentType;
        context.Request.Body = new MemoryStream(body);
        if (declareLength)
        {
            context.Request.ContentLength = body.Length;
        }
        return context;
    }

    private static async Task<MultipartForm> ParseAsync(byte[] body, string contentType = "multipart/form-data; boundary=x", string method = "POST")
    {
        var form = await ServletMultipart.GetAsync(Context(body, contentType, method));
        Assert.NotNull(form);
        return form;
    }

    private static void AssertSeq(IReadOnlyList<string> actual, params string[] expected) => Assert.Equal(expected, actual);

    private static byte[] Field(string name, string value) => MultipartBodies.Part($"form-data; name=\"{name}\"", value);

    [Fact]
    public async Task FieldsKeepFirstAppearanceOrderAndAllValues()
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [Field("a", "1"), Field("b", "2"), Field("a", "3")]));
        Assert.Equal(MultipartFailure.None, form.Failure);
        AssertSeq(form.Names, "a", "b");
        AssertSeq(form.GetValues("a"), "1", "3");
        Assert.Empty(form.GetValues("none"));
    }

    [Theory]
    [InlineData("POST")]
    [InlineData("GET")]
    [InlineData("PUT")]
    [InlineData("DELETE")]
    public async Task AnyMethodIsParsed(string method)
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [Field("a", "1")]), method: method);
        AssertSeq(form.GetValues("a"), "1");
    }

    [Theory]
    [InlineData("Multipart/Form-Data; boundary=x")]
    [InlineData("MULTIPART/FORM-DATA; boundary=\"x\"")]
    [InlineData("multipart/form-data; charset=utf-8; boundary=x")]
    public async Task ContentTypeIsCaseInsensitive(string contentType)
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [Field("token", "t")]), contentType);
        Assert.Equal(MultipartFailure.None, form.Failure);
        AssertSeq(form.GetValues("token"), "t");
    }

    [Theory]
    [InlineData("application/json")]
    [InlineData("multipart/mixed; boundary=x")]
    [InlineData("application/x-www-form-urlencoded")]
    [InlineData(null)]
    public async Task OtherContentTypesAreNotParsed(string? contentType)
    {
        var context = Context([], contentType!);
        context.Request.ContentType = contentType;
        Assert.Null(await ServletMultipart.GetAsync(context));
    }

    [Theory]
    [InlineData("multipart/form-data")]
    [InlineData("multipart/form-data;")]
    [InlineData("multipart/form-data; boundary=")]
    [InlineData("multipart/form-data; charset=utf-8")]
    public async Task MissingBoundaryIsFailure(string contentType)
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [Field("token", "t")]), contentType);
        Assert.Equal(MultipartFailure.MissingBoundary, form.Failure);
        Assert.Empty(form.Names);
    }

    [Fact]
    public async Task MissingClosingDelimiterIsMalformed()
    {
        var body = Encoding.UTF8.GetBytes("--x\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\nvalue");
        var form = await ParseAsync(body);
        Assert.Equal(MultipartFailure.Malformed, form.Failure);
        Assert.Empty(form.Names);
    }

    [Fact]
    public async Task EmptyBodyHasNoParts()
    {
        var form = await ParseAsync([]);
        Assert.Equal(MultipartFailure.None, form.Failure);
        Assert.Empty(form.Names);
    }

    [Fact]
    public async Task FiftyPartsAreAcceptedAndFiftyFirstFails()
    {
        var fields = Enumerable.Range(0, 51).Select(index => Field($"f{index}", "x")).ToList();
        var ok = await ParseAsync(MultipartBodies.Build("x", fields.Take(50)));
        Assert.Equal(MultipartFailure.None, ok.Failure);
        Assert.Equal(50, ok.Names.Count);
        var failed = await ParseAsync(MultipartBodies.Build("x", fields));
        Assert.Equal(MultipartFailure.TooLarge, failed.Failure);
        Assert.Empty(failed.Names);
    }

    [Fact]
    public async Task FilePartsCountTowardsPartLimit()
    {
        var parts = Enumerable.Range(0, 51).Select(index => MultipartBodies.Part($"form-data; name=\"u{index}\"; filename=\"a.txt\"", "x"));
        Assert.Equal(MultipartFailure.TooLarge, (await ParseAsync(MultipartBodies.Build("x", parts))).Failure);
    }

    [Fact]
    public async Task PartsThatAreNotFormDataWithNameAreSkippedAndNotCounted()
    {
        var parts = new List<byte[]>
        {
            MultipartBodies.Raw("X-Other: 1", "no disposition"),
            MultipartBodies.Part("attachment; name=\"a\"", "attachment"),
            MultipartBodies.Part("form-data", "no name"),
            MultipartBodies.Part("form-data; name=", "empty name"),
            MultipartBodies.Raw("Content-Disposition: form-data; name=\"m\"\r\nContent-Type: multipart/mixed; boundary=y", "mixed"),
        };
        parts.AddRange(Enumerable.Range(0, 50).Select(index => Field($"f{index}", "x")));
        var form = await ParseAsync(MultipartBodies.Build("x", parts));
        Assert.Equal(MultipartFailure.None, form.Failure);
        Assert.Equal(50, form.Names.Count);
        Assert.DoesNotContain("a", form.Names);
        Assert.DoesNotContain("m", form.Names);
    }

    [Fact]
    public async Task HeaderNamesAreCaseInsensitive()
    {
        var body = MultipartBodies.Build("x", [MultipartBodies.Raw("content-disposition: form-data; name=\"a\"", "1")]);
        AssertSeq((await ParseAsync(body)).GetValues("a"), "1");
    }

    [Fact]
    public async Task EmptyFilenameIsAFileNotAParameter()
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part("form-data; name=\"token\"; filename=\"\"", "secret")]));
        Assert.Equal(MultipartFailure.None, form.Failure);
        Assert.Empty(form.Names);
        var file = Assert.Single(form.Files);
        Assert.Equal("token", file.Field);
        Assert.Equal("", file.FileName);
        Assert.Equal(6, file.Length);
        Assert.Same(file, form.GetFile("token"));
    }

    [Fact]
    public async Task FilenameWithoutValueIsAFileAndFailsSpringDisposition()
    {
        // test_multipart_limits_and_errors：`name="token"; filename`（没有 =）Tomcat 认作文件，Spring ContentDisposition 无法解析
        var form = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part("form-data; name=\"token\"; filename", "t")]));
        Assert.Equal(MultipartFailure.InvalidDisposition, form.Failure);
        Assert.Empty(form.Names);
        Assert.Empty(form.Files);
    }

    [Fact]
    public async Task InvalidDispositionIsReportedOnlyAfterTheWholeBodyIsRead()
    {
        // 不合法的部件之后再超限：Tomcat 先读完并发现超限，所以是超限
        var parts = new List<byte[]> { MultipartBodies.Part("form-data; name=\"a\"; size=abc", "1") };
        parts.AddRange(Enumerable.Range(0, 50).Select(index => Field($"f{index}", "x")));
        Assert.Equal(MultipartFailure.TooLarge, (await ParseAsync(MultipartBodies.Build("x", parts))).Failure);
    }

    [Theory]
    [InlineData("; filename=\"a.png\"", "a.png")]
    [InlineData("; FILENAME=\"a.png\"", "a.png")]
    [InlineData("; filename=a.png", "a.png")]
    [InlineData("; filename=\"\"", "")]
    [InlineData("; filename= \"a\"", " \"a\"")]
    [InlineData("; filename=\"b.png\"; filename*=UTF-8''%E4%B8%AD.png", "中.png")]
    [InlineData("; filename*=UTF-8''%E4%B8%AD.png; filename=\"b.png\"", "中.png")]
    [InlineData("; filename*=ISO-8859-1''%E9.png", "\u00E9.png")]
    [InlineData("; filename*=utf8''%41.png", "A.png")]
    [InlineData("; filename*=A.png", "A.png")]
    [InlineData("; filename=\"=?UTF-8?B?5Lit5paHLnBuZw==?=\"", "中文.png")]
    [InlineData("; filename=\"=?UTF-8?B?5Lit5paHLnBuZw?=\"", "中文.png")]
    [InlineData("; filename=\"=?UTF-8?Q?=E4=B8=AD.png?=\"", "中.png")]
    [InlineData("; filename=\"=?UTF-8?Q?a_b.png?=\"", "a b.png")]
    [InlineData("; filename=\"=?GBK?B?5Lit?=\"", "=?GBK?B?5Lit?=")]
    [InlineData("; filename=\"a\\\"b.png\"", "a\"b.png")]
    [InlineData("; filename=\"a\\\\b.png\"", "a\\b.png")]
    [InlineData("; filename=\"a\\b.png\"", "a\\b.png")]
    [InlineData("; filename =\"a.png\"", null)]
    [InlineData("; name2=\"a.png\"", null)]
    public async Task FileNameFollowsSpringContentDisposition(string suffix, string? expected)
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part($"form-data; name=\"file\"{suffix}", "data")]));
        Assert.Equal(MultipartFailure.None, form.Failure);
        if (suffix.Contains("filename", StringComparison.OrdinalIgnoreCase))
        {
            // Tomcat 认作文件的部件都不是参数；Spring 取不到文件名的部件（`filename =`）GetFile 取不到
            Assert.Empty(form.Names);
        }
        if (expected is null)
        {
            Assert.Null(form.GetFile("file"));
        }
        else
        {
            var file = form.GetFile("file");
            Assert.NotNull(file);
            Assert.Equal(expected, file.FileName);
        }
    }

    [Theory]
    [InlineData("; filename")]
    [InlineData("; size=abc")]
    [InlineData("; size=")]
    [InlineData("; foo=\"")]
    [InlineData("; filename*=GBK''%E4")]
    [InlineData("; filename*=UTF-8''%ZZ")]
    [InlineData("; filename*=UTF-8''a b")]
    [InlineData("; filename=\"=?UTF-8?B?A?=\"")]
    [InlineData("; filename=\"=?UTF-8?Q?=Z1?=\"")]
    [InlineData("; filename=\"=?-x?B?QQ==?=\"")]
    public async Task UnparsableSpringDispositionFailsTheRequest(string suffix)
    {
        var form = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part($"form-data; name=\"f\"{suffix}", "data")]));
        Assert.Equal(MultipartFailure.InvalidDisposition, form.Failure);
        Assert.Empty(form.Names);
        Assert.Empty(form.Files);
    }

    [Fact]
    public async Task FileGetFileTakesTheFirstNamedFileWithSpringFilename()
    {
        var body = MultipartBodies.Build("x",
        [
            MultipartBodies.Part("form-data; name=\"other\"; filename=\"o.txt\"", "o"),
            MultipartBodies.Part("form-data; name=\"file\"; filename =\"skipped.txt\"", "skipped"),
            MultipartBodies.Part("form-data; name=\"file\"; filename=\"first.txt\"", "first"),
            MultipartBodies.Part("form-data; name=\"file\"; filename=\"second.txt\"", "second"),
        ]);
        var form = await ParseAsync(body);
        var file = form.GetFile("file");
        Assert.NotNull(file);
        Assert.Equal("first.txt", file.FileName);
        await using var content = file.OpenRead();
        using var reader = new StreamReader(content);
        Assert.Equal("first", await reader.ReadToEndAsync(TestContext.Current.CancellationToken));
    }

    [Fact]
    public async Task TextFieldBytesAreDecodedWithJavaReplacementRules()
    {
        // 截断的 E4 B8 得到一个 U+FFFD（Java 解码器），完整字符与 BOM 原样
        var invalid = MultipartBodies.Part("form-data; name=\"a\"", [0xE4, 0xB8, (byte)'o', (byte)'k']);
        var valid = MultipartBodies.Part("form-data; name=\"b\"", "中文\uFEFF");
        // 代理码整个换成一个
        var surrogate = MultipartBodies.Part("form-data; name=\"c\"", [0xED, 0xA0, 0x80, (byte)'c']);
        var form = await ParseAsync(MultipartBodies.Build("x", [invalid, valid, surrogate]));
        AssertSeq(form.GetValues("c"), "\uFFFDc");
        AssertSeq(form.GetValues("a"), "\uFFFDok");
        AssertSeq(form.GetValues("b"), "中文\uFEFF");
    }

    [Fact]
    public async Task TextFieldNameIsTrimmedAndEncodedWordsAreDecoded()
    {
        var parts = new[]
        {
            Field("  a  ", "1"),
            MultipartBodies.Part("form-data; name*=UTF-8''%E4%B8%AD", "2"),
            MultipartBodies.Part("form-data; name=\"=?UTF-8?B?5Lit5paH?=\"", "3"),
        };
        var form = await ParseAsync(MultipartBodies.Build("x", parts));
        AssertSeq(form.Names, "a", "中", "中文");
    }

    [Fact]
    public async Task DeclaredContentLengthOverLimitFailsWithoutReading()
    {
        var context = Context([], declareLength: false);
        context.Request.Body = new ThrowingStream();
        context.Request.ContentLength = 32L * 1024 * 1024 + 1;
        var form = await ServletMultipart.GetAsync(context);
        Assert.Equal(MultipartFailure.TooLarge, form!.Failure);
    }

    [Fact]
    public async Task UnknownLengthBodyOver32MiBFails()
    {
        // 三个 12 MiB 文件共 36 MiB，不声明长度：按流式计数超限
        var chunk = new string('a', 12 * 1024 * 1024);
        var parts = Enumerable.Range(0, 3).Select(index => MultipartBodies.Part($"form-data; name=\"f{index}\"; filename=\"a.bin\"", chunk));
        var context = Context(MultipartBodies.Build("x", parts), declareLength: false);
        var form = await ServletMultipart.GetAsync(context);
        Assert.Equal(MultipartFailure.TooLarge, form!.Failure);
        Assert.Empty(form.Files);
    }

    [Fact]
    public async Task SinglePartLimitIs16MiB()
    {
        var exact = new byte[16 * 1024 * 1024];
        using var ok = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part("form-data; name=\"file\"; filename=\"a.bin\"", exact)]));
        Assert.Equal(MultipartFailure.None, ok.Failure);
        Assert.Equal(exact.Length, ok.GetFile("file")!.Length);
        var over = new byte[exact.Length + 1];
        var failed = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part("form-data; name=\"file\"; filename=\"a.bin\"", over)]));
        Assert.Equal(MultipartFailure.TooLarge, failed.Failure);
    }

    [Fact]
    public async Task TextFieldsAreLimitedToTwoMiBInTotal()
    {
        var half = new string('a', 1024 * 1024);
        var ok = await ParseAsync(MultipartBodies.Build("x", [Field("a", half), Field("b", new string('b', 1024 * 1024 - 8))]));
        Assert.Equal(MultipartFailure.None, ok.Failure);
        var failed = await ParseAsync(MultipartBodies.Build("x", [Field("a", half), Field("b", half), Field("c", "x")]));
        Assert.Equal(MultipartFailure.TooLarge, failed.Failure);
        // 文件内容不计入文本字段合计
        var file = new string('f', 3 * 1024 * 1024);
        var withFile = await ParseAsync(MultipartBodies.Build("x", [MultipartBodies.Part("form-data; name=\"f\"; filename=\"a.txt\"", file), Field("a", "1")]));
        Assert.Equal(MultipartFailure.None, withFile.Failure);
        withFile.Dispose();
    }

    /// <summary>Tomcat 从边界的下一行数到空行为止，结尾的 <c>\r\n\r\n</c> 都算在内：512 字节通过，513 起超限。</summary>
    [Theory]
    [InlineData(512, MultipartFailure.None)]
    [InlineData(513, MultipartFailure.TooLarge)]
    [InlineData(514, MultipartFailure.TooLarge)]
    [InlineData(515, MultipartFailure.TooLarge)]
    public async Task PartHeaderLimitCountsTheBlankLine(int size, MultipartFailure expected)
    {
        const string prefix = "Content-Disposition: form-data; name=\"a\"; filename=\"a.txt\"\r\nX-Pad: ";
        var part = MultipartBodies.Raw(prefix + new string('p', size - prefix.Length - "\r\n\r\n".Length), "");
        Assert.Equal(size, part.Length);
        using var form = await ParseAsync(MultipartBodies.Build("x", [part]));
        Assert.Equal(expected, form.Failure);
    }

    /// <summary>按原始字节计：冒号后没有空格、多出的空白都照算；前导内容、正文里不在行首的分隔符不影响后面部件的计数。</summary>
    [Theory]
    [InlineData("Content-Disposition:form-data; name=\"a\"\r\nX-Pad:", 512, MultipartFailure.None)]
    [InlineData("Content-Disposition:form-data; name=\"a\"\r\nX-Pad:", 513, MultipartFailure.TooLarge)]
    [InlineData("Content-Disposition:  form-data; name=\"a\"\r\nX-Pad:   ", 512, MultipartFailure.None)]
    [InlineData("Content-Disposition:  form-data; name=\"a\"\r\nX-Pad:   ", 513, MultipartFailure.TooLarge)]
    public async Task PartHeaderLimitCountsRawBytes(string prefix, int size, MultipartFailure expected)
    {
        var first = MultipartBodies.Part("form-data; name=\"b\"; filename=\"b.txt\"", "a--x\r\n-x--\r\n\r\n--y\r\r\n");
        var part = MultipartBodies.Raw(prefix + new string('p', size - prefix.Length - "\r\n\r\n".Length), "1");
        using var form = await ParseAsync([.. "前导 --y\r\n"u8, .. MultipartBodies.Build("x", [first, part])]);
        Assert.Equal(expected, form.Failure);
        AssertSeq(form.GetValues("a"), expected == MultipartFailure.None ? ["1"] : []);
    }

    /// <summary>请求体逐字节到达、边界本身有重复前缀时，分段与 MultipartReader 一致。</summary>
    [Theory]
    [InlineData("x")]
    [InlineData("----WebKitFormBoundary7MA4YWxkTrZu0gW")]
    [InlineData("--a--a--ab")]
    public async Task PartHeaderCountSurvivesSplitReads(string boundary)
    {
        var parts = Enumerable.Range(0, 20).Select(index =>
            MultipartBodies.Part($"form-data; name=\"f{index}\"", $"\r\n--{boundary[..^1]}\r\n\r\n--\r\n{index}\r"));
        var context = Context(MultipartBodies.Build(boundary, parts), "multipart/form-data; boundary=" + boundary);
        context.Request.Body = new OneByteStream(context.Request.Body);
        using var form = (await ServletMultipart.GetAsync(context))!;
        Assert.Equal(MultipartFailure.None, form.Failure);
        Assert.Equal(20, form.Names.Count);
    }

    [Fact]
    public async Task PartHeaderOver512BytesFails()
    {
        var small = MultipartBodies.Raw("Content-Disposition: form-data; name=\"a\"\r\nX-Pad: " + new string('p', 400), "1");
        Assert.Equal(MultipartFailure.None, (await ParseAsync(MultipartBodies.Build("x", [small]))).Failure);
        var big = MultipartBodies.Raw("Content-Disposition: form-data; name=\"a\"\r\nX-Pad: " + new string('p', 500), "1");
        Assert.Equal(MultipartFailure.TooLarge, (await ParseAsync(MultipartBodies.Build("x", [big]))).Failure);
        // 超过 MultipartReader 的读取硬上限同样按超限
        var huge = MultipartBodies.Raw("Content-Disposition: form-data; name=\"a\"\r\nX-Pad: " + new string('p', 20000), "1");
        Assert.Equal(MultipartFailure.TooLarge, (await ParseAsync(MultipartBodies.Build("x", [huge]))).Failure);
    }

    [Fact]
    public async Task LargeFilesSpillToTempFileAndAreDeletedOnDispose()
    {
        var content = new byte[MultipartFile.SpillThreshold + 1000];
        Random.Shared.NextBytes(content);
        var small = new byte[100];
        Random.Shared.NextBytes(small);
        var form = await ParseAsync(MultipartBodies.Build("x",
        [
            MultipartBodies.Part("form-data; name=\"big\"; filename=\"big.bin\"", content),
            MultipartBodies.Part("form-data; name=\"small\"; filename=\"small.bin\"", small),
        ]));
        var big = form.GetFile("big")!;
        var tempPath = big.TempPath;
        Assert.NotNull(tempPath);
        Assert.True(File.Exists(tempPath));
        Assert.Null(form.GetFile("small")!.TempPath);
        await using (var stream = big.OpenRead())
        {
            using var copy = new MemoryStream();
            await stream.CopyToAsync(copy, TestContext.Current.CancellationToken);
            Assert.Equal(content, copy.ToArray());
        }
        await using (var stream = form.GetFile("small")!.OpenRead())
        {
            using var copy = new MemoryStream();
            await stream.CopyToAsync(copy, TestContext.Current.CancellationToken);
            Assert.Equal(small, copy.ToArray());
        }
        form.Dispose();
        Assert.False(File.Exists(tempPath));
    }

    [Fact]
    public async Task FailureAfterSpillDeletesTempFile()
    {
        var content = new byte[MultipartFile.SpillThreshold + 1000];
        var parts = new List<byte[]> { MultipartBodies.Part("form-data; name=\"big\"; filename=\"big.bin\"", content) };
        parts.AddRange(Enumerable.Range(0, 51).Select(index => Field($"f{index}", "x")));
        var before = Directory.GetFiles(Path.GetTempPath(), "yudao-multipart-*").ToHashSet();
        var form = await ParseAsync(MultipartBodies.Build("x", parts));
        Assert.Equal(MultipartFailure.TooLarge, form.Failure);
        Assert.Empty(form.Files);
        Assert.DoesNotContain(Directory.GetFiles(Path.GetTempPath(), "yudao-multipart-*"), path => !before.Contains(path) && File.Exists(path));
    }

    [Fact]
    public async Task ResultIsParsedOnceAndCachedIncludingFailure()
    {
        var context = Context(MultipartBodies.Build("x", [Field("a", "1")]));
        var first = await ServletMultipart.GetAsync(context);
        var second = await ServletMultipart.GetAsync(context);
        Assert.Same(first, second);
        var broken = Context(Encoding.UTF8.GetBytes("--x\r\nContent-Disposition: form-data; name=\"a\"\r\n\r\nv"));
        var failed = await ServletMultipart.GetAsync(broken);
        Assert.Same(failed, await ServletMultipart.GetAsync(broken));
        Assert.Equal(MultipartFailure.Malformed, failed!.Failure);
    }

    [Fact]
    public async Task ParametersPutQueryFirstThenMultipartFields()
    {
        // test_logout_reads_multipart_text_field：查询串优先于 multipart 字段；带 filename 的部件（包括空文件名）不是参数
        var context = Context(MultipartBodies.Build("x", [Field("token", "real"), Field("a", "1"), Field("b", "2")]), query: "?token=not-a-token&q=0");
        Assert.Equal(QueryThenField, await ServletParameters.GetAllAsync(context, "token"));
        Assert.Equal("not-a-token", await ServletParameters.GetAsync(context, "token"));
        AssertSeq(await ServletParameters.NamesAsync(context), "token", "q", "a", "b");
    }

    [Theory]
    [InlineData("a.txt")]
    [InlineData("")]
    public async Task FileTokenPartsAreNotParameters(string fileName)
    {
        var context = Context(MultipartBodies.Build("x", [MultipartBodies.Part($"form-data; name=\"token\"; filename=\"{fileName}\"", "secret")]), query: "?token=not-a-token");
        Assert.Equal(QueryOnly, await ServletParameters.GetAllAsync(context, "token"));
    }

    [Fact]
    public async Task FailedMultipartLeavesOnlyTheQueryString()
    {
        var parts = Enumerable.Range(0, 51).Select(index => Field($"f{index}", "x")).Append(Field("token", "t"));
        var context = Context(MultipartBodies.Build("x", parts), query: "?q=1");
        Assert.Null(await ServletParameters.GetAsync(context, "token"));
        Assert.Null(await ServletParameters.GetAsync(context, "f0"));
        AssertSeq(await ServletParameters.NamesAsync(context), "q");
    }

    [Fact]
    public async Task NamesKeepQueryFirstThenFirstAppearance()
    {
        var context = Context(MultipartBodies.Build("x", [Field("a", "1"), Field("q", "2"), Field("b", "3"), Field("a", "4")]), query: "?q=0");
        Assert.Equal(ParameterOrder, await ServletParameters.NamesAsync(context));
    }

    [Fact]
    public async Task CheckThrowsBusinessErrorForLimitsAndSystemErrorOtherwise()
    {
        var tooMany = Context(MultipartBodies.Build("x", Enumerable.Range(0, 51).Select(index => Field($"f{index}", "x"))));
        var exception = await Assert.ThrowsAsync<ServiceException>(() => ServletMultipart.CheckAsync(tooMany));
        Assert.Equal(GlobalErrorCodes.BadRequest.Code, exception.Code);
        Assert.Equal("上传文件过大，请调整后重试", exception.Message);

        var secret = "SECRET-TOKEN-VALUE";
        var broken = Context(Encoding.UTF8.GetBytes($"--x\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\n{secret}"));
        var malformed = await Assert.ThrowsAsync<InvalidOperationException>(() => ServletMultipart.CheckAsync(broken));
        Assert.DoesNotContain(secret, malformed.Message, StringComparison.Ordinal);

        var bad = Context(MultipartBodies.Build("x", [MultipartBodies.Part($"form-data; name=\"token\"; filename; x={secret}", secret)]));
        var disposition = await Assert.ThrowsAsync<InvalidOperationException>(() => ServletMultipart.CheckAsync(bad));
        Assert.DoesNotContain(secret, disposition.Message, StringComparison.Ordinal);

        var noBoundary = Context([], "multipart/form-data");
        await Assert.ThrowsAsync<InvalidOperationException>(() => ServletMultipart.CheckAsync(noBoundary));

        var good = Context(MultipartBodies.Build("x", [Field("a", "1")]));
        await ServletMultipart.CheckAsync(good);
        await ServletMultipart.CheckAsync(Context([], "application/json"));
    }

    /// <summary>每次只给一个字节。</summary>
    private sealed class OneByteStream(Stream inner) : ThrowingStream
    {
        public override ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default) =>
            inner.ReadAsync(buffer[..Math.Min(1, buffer.Length)], cancellationToken);
    }

    /// <summary>读取即抛出，验证声明长度超限时不读请求体。</summary>
    private class ThrowingStream : Stream
    {
        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new InvalidOperationException("不应读取请求体");

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}

/// <summary>
/// 组装 multipart 请求体的测试工具。
/// </summary>
internal static class MultipartBodies
{
    public static byte[] Part(string disposition, string content) => Raw("Content-Disposition: " + disposition, Encoding.UTF8.GetBytes(content));

    public static byte[] Part(string disposition, byte[] content) => Raw("Content-Disposition: " + disposition, content);

    public static byte[] Raw(string headers, string content) => Raw(headers, Encoding.UTF8.GetBytes(content));

    public static byte[] Raw(string headers, byte[] content)
    {
        using var stream = new MemoryStream();
        stream.Write(Encoding.UTF8.GetBytes(headers + "\r\n\r\n"));
        stream.Write(content);
        return stream.ToArray();
    }

    /// <summary>每个部件前加 <c>--boundary\r\n</c>、后加 <c>\r\n</c>，末尾加结束分隔符。</summary>
    public static byte[] Build(string boundary, IEnumerable<byte[]> parts)
    {
        using var stream = new MemoryStream();
        foreach (var part in parts)
        {
            stream.Write(Encoding.UTF8.GetBytes($"--{boundary}\r\n"));
            stream.Write(part);
            stream.Write("\r\n"u8);
        }
        stream.Write(Encoding.UTF8.GetBytes($"--{boundary}--\r\n"));
        return stream.ToArray();
    }
}
